"""Compare exact dense rankings without touching the application index."""
import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np

import engine
from evals.metrics.passages import score
from evals.runners.passages import dataset, describe, sha, snapshot

QWEN = 'qwen3-embedding:8b-q8_0'
INSTRUCTION = 'Instruct: Retrieve passages from books that answer the question.\nQuery: '


def local_digest():
    matches = [m for m in engine.ollama('tags')['models'] if m.get('name') == QWEN]
    if (len(matches) != 1 or not matches[0].get('digest') or matches[0].get('remote_host')
            or matches[0].get('remote_model')):
        raise ValueError(f'Expected the local {QWEN} model')
    return matches[0]['digest']


def embed(texts, qwen, query=False):
    if qwen:
        inputs = [INSTRUCTION + text for text in texts] if query else texts
        response = engine.ollama('embed', dict(model=QWEN, input=inputs, truncate=False,
                                              options={'num_ctx': 2048}), timeout=600)
        if response.get('model') != QWEN:
            raise ValueError('Unexpected embedding model')
        raw = response['embeddings']
    else:
        raw = engine.make_vectors(texts, query=query)
    matrix = np.asarray(raw, dtype=np.float32)
    if matrix.shape != (len(texts), 4096 if qwen else 256) or not np.isfinite(matrix).all():
        raise ValueError('Invalid embedding batch')
    lengths = np.linalg.norm(matrix, axis=1, keepdims=True)
    if not np.isfinite(lengths).all() or (lengths == 0).any():
        raise ValueError('Invalid embedding norm')
    return matrix / lengths


def rank(case, spans, vectors, query):
    scope = set(case['allowed_revision_ids'])
    indices = [i for i, s in enumerate(spans) if s['revision_id'] in scope]
    scores = vectors[indices] @ query
    order = np.argsort(-scores, kind='stable')[:50]
    hits = [spans[indices[i]] for i in order]
    return dict(query_id=case['query_id'], split=case['split'], cluster=case['cluster'],
                language_pair=case['language_pair'], hits=hits, **score(case, hits))


def run(split, qwen):
    revisions, cases, meta = dataset()
    cases = [c for c in cases if c['split'] == split]
    version = local_digest() if qwen else engine.embedding_version()
    if not version:
        raise ValueError('Missing local weights')
    with snapshot(revisions, False) as (_, mapping, _):
        with engine.database() as db:
            rows = db.execute('SELECT id,body FROM chunks ORDER BY id').fetchall()
        spans = [mapping[row['id']] for row in rows]
        texts = [row['body'] for row in rows]
    start = perf_counter()
    vectors = np.concatenate([embed(texts[i:i+8], qwen) for i in range(0, len(texts), 8)])
    build_ms = (perf_counter() - start) * 1000
    results = []
    for case in cases:
        start = perf_counter()
        query = embed([case['question']], qwen, query=True)[0]
        record = rank(case, spans, vectors, query)
        record['ms'] = round((perf_counter() - start) * 1000, 3)
        results.append(record)
    if version != (local_digest() if qwen else engine.embedding_version()):
        raise RuntimeError('Model changed during evaluation')
    return dict(**meta, split=split, encoder=QWEN if qwen else engine.EMBED, digest=version,
                instruction=INSTRUCTION if qwen else None, dimensions=vectors.shape[1],
                engine_sha256=sha(Path(engine.__file__).read_bytes()), chunks=len(texts),
                build_ms=round(build_ms, 3), summary=describe(results), cases=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', choices=['potion', 'qwen'], required=True)
    parser.add_argument('--split', choices=['dev', 'holdout'], default='dev')
    args = parser.parse_args()
    print(json.dumps(run(args.split, args.model == 'qwen'), ensure_ascii=False, allow_nan=False))
