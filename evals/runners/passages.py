"""Evaluate the existing search stack on a private, disposable index."""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import sys
from statistics import median, mean
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import engine
from evals.metrics.passages import check_scope, covers, score

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'evals' / 'datasets'
MODES = ('lexical', 'lexical-rerank', 'hybrid', 'hybrid-rerank')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_rows(path):
    raw = path.read_bytes()
    return [json.loads(line) for line in raw.decode('utf-8').splitlines()], sha(raw)


def validate(books, cases):
    revisions = {}
    paths, clusters, ids, questions = set(), {}, set(), set()
    for b in books:
        key, name = b['revision_id'], b['path']
        if (key in revisions or name in paths or Path(name).name != name
                or '/' in name or '\\' in name or ':' in name
                or not name.endswith(('.md', '.txt'))):
            raise ValueError(f'Invalid revision or path: {key}')
        if not b['text'] or sha(b['text'].encode()) != b['sha256']:
            raise ValueError(f'Content mismatch: {key}')
        if b['split'] not in ('dev', 'holdout') or clusters.setdefault(b['cluster'], b['split']) != b['split']:
            raise ValueError(f'Split leakage: {key}')
        revisions[key] = b
        paths.add(name)
    for c in cases:
        key, q = c['query_id'], c['question']
        allowed = c['allowed_revision_ids']
        groups = c['evidence_groups']
        if (key in ids or not q.strip() or q in questions or not allowed
                or len(set(allowed)) != len(allowed) or not set(allowed) <= revisions.keys()
                or c['split'] != clusters.get(c['cluster']) or any(not g for g in groups)
                or c['answerable'] is not bool(groups)):
            raise ValueError(f'Invalid question: {key}')
        ids.add(key)
        questions.add(q)
        seen = set()
        for denied, spans in ((False, [s for g in groups for s in g] + c['partial_spans']),
                              (True, c['forbidden_spans'])):
            for s in spans:
                rev, start, end = s['revision_id'], s['start'], s['end']
                b = revisions[rev]
                if (b['cluster'] != c['cluster'] or (rev in allowed) == denied
                        or type(start) is not int or type(end) is not int
                        or not 0 <= start < end <= len(b['text'])
                        or not b['text'][start:end].strip() or (rev, start, end) in seen):
                    raise ValueError(f'Invalid span: {key}')
                seen.add((rev, start, end))
    return revisions


def dataset():
    books, corpus_sha = read_rows(DATA / 'passage-corpus.jsonl')
    cases, labels_sha = read_rows(DATA / 'passages.jsonl')
    return validate(books, cases), cases, dict(corpus_sha256=corpus_sha, labels_sha256=labels_sha)


def locate(book, body):
    """Refuse ambiguous alignments. Never use a fuzzy match or a chunk ID as a span."""
    start = book['text'].find(body)
    if not body or start < 0 or book['text'].find(body, start + 1) != -1:
        raise ValueError(f"Unmappable source: {book['revision_id']}")
    return dict(revision_id=book['revision_id'], start=start, end=start + len(body))


def inventory(revisions):
    by_path = {b['path']: b for b in revisions.values()}
    ids, spans = {}, {}
    with engine.database() as db:
        for record in db.execute('SELECT id,path,signature,flag,n FROM books'):
            b = by_path[record['path']]
            if record['flag'] != 'ok' or not record['n'] or record['signature'] != 'v3:' + b['sha256']:
                raise ValueError(f"Invalid index: {record['path']}")
            ids[b['revision_id']] = record['id']
            for row in db.execute('SELECT id,body FROM chunks WHERE book=?', (record['id'],)):
                spans[row['id']] = locate(b, row['body'])
    if set(ids) != revisions.keys():
        raise ValueError('Incomplete corpus')
    return ids, spans


@contextmanager
def snapshot(revisions, semantic):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        with patch.multiple(engine, BOOKS=root / 'books', DB=root / 'test.db', STATE=root,
                            status=dict(engine.status)), patch.object(engine.exact_search,'dictionary',return_value={}):
            with patch.object(engine, 'ollama', side_effect=ValueError('offline')):
                engine.init()
                for b in revisions.values():
                    (engine.BOOKS / b['path']).write_bytes(b['text'].encode())
                start = perf_counter()
                engine.index()
            ids, spans = inventory(revisions)
            timing = dict(index_ms=round((perf_counter() - start) * 1000, 3))
            if semantic:
                start = perf_counter()
                engine.embed()
                timing['embed_ms'] = round((perf_counter() - start) * 1000, 3)
                with engine.database() as db:
                    vectors = db.execute('SELECT count(*) FROM vec WHERE model=?',
                                         (engine.embedding_version(),)).fetchone()[0]
                    if vectors != len(spans):
                        raise ValueError('Incomplete vector index')
            yield ids, spans, timing


def timed(trace, name, fn):
    def wrapped(*args, **kwargs):
        start = perf_counter()
        result = fn(*args, **kwargs)
        trace.setdefault(name, []).append(dict(ms=round((perf_counter() - start) * 1000, 3),
                                               ids=list(result)))
        return result
    return wrapped


def run_case(c, revisions, ids, spans, mode):
    trace = {}
    semantic, rerank = mode.startswith('hybrid'), mode.endswith('-rerank')
    with ExitStack() as stack:
        for method in ('lexical', 'term_hits', 'vector_search', 'rerank'):
            stack.enter_context(patch.object(engine, method, timed(trace, method, getattr(engine, method))))
        start = perf_counter()
        result = engine.retrieval(c['question'], [ids[x] for x in c['allowed_revision_ids']],
                                  semantic, limit=50, scoped=True, reranking=rerank)
        elapsed = round((perf_counter() - start) * 1000, 3)
    if semantic and (not trace.get('vector_search') or result['mode'] != 'По словам и смыслу'):
        raise RuntimeError(f"{c['query_id']}: semantic fallback: {result['warning']}")
    raw, shown, pool = [], [], set()
    for name in ('lexical', 'term_hits', 'vector_search'):
        for call in trace.get(name, []):
            hits = [spans[k] for k in call['ids']]
            check_scope(c, hits)
            pool.update(call['ids'])
    with engine.database() as db:
        for item in result['items']:
            engine.source_text(db, item)
            hit = spans[item['id']]
            book = revisions[hit['revision_id']]
            if item['path'] != book['path'] or item['signature'] != 'v3:' + book['sha256']:
                raise ValueError('Wrong source revision')
            raw.append(hit)
            expanded = locate(book, item['body'])
            if not (expanded['start'] <= hit['start'] and expanded['end'] >= hit['end']):
                raise ValueError('Display no longer contains original span')
            shown.append(expanded)
    check_scope(c, shown)
    reranks = trace.get('rerank', [])
    if rerank and not reranks:
        raise RuntimeError('Reranking was skipped')
    if reranks and not set(reranks[0]['ids']) <= pool:
        raise RuntimeError('Reranking introduced an unknown candidate')
    if rerank and 'Переранжирование недоступно' in result['warning']:
        raise RuntimeError('Reranking failed')
    groups = c['evidence_groups']
    covered = {i for i, g in enumerate(groups) if any(
        covers(spans[k], s) for k in pool for s in g)}
    return dict(query_id=c['query_id'], split=c['split'], cluster=c['cluster'],
                language_pair=c['language_pair'], category=c['category'], ms=elapsed,
                warning=result['warning'], stages=trace, candidates=len(pool),
                candidate_groups=sorted(covered), hits=raw, displayed=shown, **score(c, raw))


def describe(rows):
    positives = [x for x in rows if 'recall50' in x]
    negatives = [x for x in rows if 'returned_any' in x]
    times = sorted(x['ms'] for x in rows)
    data = dict(n=len(rows), answerable=len(positives), negative=len(negatives),
                negative_with_hits=sum(x['returned_any'] for x in negatives),
                p50_ms=median(times), p95_ms=times[(95 * len(times) + 99) // 100 - 1])
    if positives:
        data.update({k: mean(x[k] for x in positives) for k in ('recall50', 'all50', 'ndcg10', 'mrr')})
    return data


def run(split, modes):
    revisions, cases, metadata = dataset()
    selected = [c for c in cases if c['split'] == split]
    if not selected or not modes or not set(modes) <= set(MODES):
        raise ValueError('Unknown split or mode')
    semantic = any(m.startswith('hybrid') for m in modes)
    with snapshot(revisions, semantic) as (ids, spans, times):
        report = dict(**metadata, split=split, python=platform.python_version(),
                      sqlite=sqlite3.sqlite_version, platform=sys.platform,
                      engine_sha256=sha(Path(engine.__file__).read_bytes()),
                      runner_sha256=sha(Path(__file__).read_bytes()),
                      encoder=engine.embedding_version() if semantic else None,
                      dictionary='disabled', chunks=len(spans), books=len(ids), build=times,
                      modes={})
        for mode in modes:
            rows = [run_case(c, revisions, ids, spans, mode) for c in selected]
            by_lang = {key: describe([r for r in rows if r['language_pair'] == key])
                       for key in sorted({r['language_pair'] for r in rows})}
            report['modes'][mode] = dict(summary=describe(rows), by_language=by_lang, cases=rows)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split', choices=['dev', 'holdout'], default='dev')
    parser.add_argument('--mode', action='append', choices=MODES)
    parser.add_argument('--validate', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.validate:
        revisions, cases, meta = dataset()
        result = dict(**meta, books=len(revisions), cases=len(cases))
    else:
        result = run(args.split, args.mode or MODES)
    payload = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.output:
        with args.output.open('x', encoding='utf-8', newline='\n') as out:
            out.write(payload)
    else:
        print(payload)


if __name__ == '__main__':
    main()
