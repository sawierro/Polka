"""Compare extractive answers from gold spans and retrieved chunks on the same questions."""
import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter

import engine
from evals.metrics.passages import check_scope, score
from evals.runners.passages import dataset
from llm.registry import options


def answer(case, spans, revisions, model):
    check_scope(case, spans)
    snippets = [revisions[s['revision_id']]['text'][s['start']:s['end']] for s in spans]
    prompt = ('Choose the passages that directly answer the question. Return only their numbers '
              'separated by commas. Return 0 when evidence is insufficient.\n'
              + case['question'] + '\n' +
              '\n'.join(f'{i}. {text}' for i, text in enumerate(snippets, 1)))
    request = dict(model=model, messages=[dict(role='user', content=prompt)], stream=False,
                   options=dict(options(model), num_predict=12, seed=41))
    start = perf_counter()
    response = engine.ollama('chat', request, timeout=600)
    elapsed = (perf_counter() - start) * 1000
    if response['model'] != model or not response['done']:
        raise RuntimeError('Unexpected generator response')
    output = response['message']['content'].strip()
    parts = [s.strip() for s in output.split(',')]
    valid = output == '0' or all(p in {str(i+1) for i in range(len(spans))} for p in parts)
    selected = [spans[int(p)-1] for p in parts] if valid and output != '0' else []
    return dict(output=output, valid=valid, refused=output == '0',
                complete=score(case, selected).get('all50', False),
                elapsed_ms=round(elapsed, 2), input_tokens=response.get('prompt_eval_count'))


def run(report):
    revisions, labels, hashes = dataset()
    if any(report[k] != v for k, v in hashes.items()):
        raise ValueError('Corpus or labels changed')
    cases = {c['query_id']: c for c in labels if c['split'] == report['split']}
    hits = {row['query_id']: row['hits'] for row in report['cases']}
    if hits.keys() != cases.keys() or len(hits) != len(report['cases']):
        raise ValueError('Unpaired retrieval report')
    model = engine.STRONG
    digest = next(m['digest'] for m in engine.local_models() if m['name'] == model)
    results = []
    for key, case in cases.items():
        gold = [group[0] for group in case['evidence_groups']]
        row = dict(query_id=key, answerable=case['answerable'])
        for mode, spans in [('gold', gold), ('retrieved', hits[key][:3])]:
            row[mode] = answer(case, spans, revisions, model)
        results.append(row)
    summary = {}
    for mode in ('gold', 'retrieved'):
        positives = [r[mode] for r in results if r['answerable']]
        negatives = [r[mode] for r in results if not r['answerable']]
        summary[mode] = dict(positive=len(positives), complete=sum(r['complete'] for r in positives),
                             refusals=sum(r['refused'] for r in positives), negative=len(negatives),
                             false_selections=sum(r['valid'] and not r['refused'] for r in negatives),
                             invalid=sum(not r[mode]['valid'] for r in results),
                             median_ms=median(r[mode]['elapsed_ms'] for r in results))
    return dict(**hashes, model=model, digest=digest, encoder=report['digest'], split=report['split'],
                summary=summary, cases=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    print(json.dumps(run(json.loads(args.report.read_text(encoding='utf-8-sig'))), indent=2))
