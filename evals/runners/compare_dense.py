"""Compare complete exact-search reports against the current passage labels."""
import argparse
import json
from pathlib import Path

from evals.metrics.passages import paired_delta, score
from evals.runners.passages import dataset, describe, snapshot


def observations(report, cases, spans):
    rows = report['cases']
    if len(rows) != len(cases) or {r['query_id'] for r in rows} != cases.keys():
        raise ValueError('Incomplete or duplicate questions')
    results = []
    for row in rows:
        case = cases[row['query_id']]
        hits = row['hits']
        if (len(hits) > 50 or any(hit not in spans for hit in hits)
                or len({(h['revision_id'], h['start'], h['end']) for h in hits}) != len(hits)):
            raise ValueError(f"Unknown passage or excessive results: {case['query_id']}")
        results.append(dict(query_id=case['query_id'], split=case['split'],
                            language_pair=case['language_pair'], cluster=case['cluster'],
                            ms=row['ms'], **score(case, hits)))
    return results


def compare(base, candidate):
    revisions, labels, hashes = dataset()
    split = base['split']
    if base['engine_sha256'] != candidate['engine_sha256']:
        raise ValueError('Different search implementations')
    if base['digest'] == candidate['digest']:
        raise ValueError('Expected two distinct encoders')
    cases = {c['query_id']: c for c in labels if c['split'] == split}
    with snapshot(revisions, False) as (_, mapping, _):
        spans = list(mapping.values())
    for report in (base, candidate):
        if (report['split'] != split or report['chunks'] != len(spans)
                or any(report[k] != v for k, v in hashes.items())):
            raise ValueError('Different split, corpus, labels or chunk count')
    before = observations(base, cases, spans)
    after = observations(candidate, cases, spans)
    interval = paired_delta(before, after)
    old, new = describe(before), describe(after)
    by_language = {}
    baseline = {r['query_id']: r for r in before}
    for lang in sorted({r['language_pair'] for r in after}):
        rows = [r for r in after if r['language_pair'] == lang]
        losses = [r['query_id'] for r in rows if 'ndcg10' in r
                  and r['ndcg10'] < baseline[r['query_id']]['ndcg10']]
        by_language[lang] = dict(base=describe([baseline[r['query_id']] for r in rows]),
                                 candidate=describe(rows), losses=losses)
    return dict(**hashes, split=split, base=base['digest'], candidate=candidate['digest'],
                baseline=old, result=new, ndcg10_interval=interval, by_language=by_language,
                scope_violations=0, passed=split == 'holdout' and interval['low'] > 0
                and new['recall50'] >= old['recall50'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('candidate', type=Path)
    args = parser.parse_args()
    reports = [json.loads(path.read_text(encoding='utf-8-sig')) for path in (args.base, args.candidate)]
    print(json.dumps(compare(*reports), ensure_ascii=False, indent=2, allow_nan=False))
