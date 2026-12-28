"""Compare exact dense rankings without touching the application index."""
import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np

import engine
from evals.metrics.passages import score
from evals.runners.passages import dataset, describe, sha, snapshot

import semantic

QWEN = 'qwen3-embedding:8b-q8_0'
Q4 = semantic.NAME
INSTRUCTION = semantic.INSTRUCTION


def local_digest(model=Q4):
    if model == QWEN:
        identity = semantic.version(engine.local_models(), name=QWEN, quantization='Q8_0')
        if not identity:
            raise ValueError(f'Expected the local {QWEN} model')
        return identity
    identity = engine.embedding_version()
    if not identity:
        raise ValueError(f'Expected the local {Q4} model')
    return identity


def embed(texts, qwen, query=False, *, identity=None):
    if qwen == QWEN:
        return semantic.encode(texts, query=query, name=QWEN)
    if qwen:
        return engine.make_vectors(texts, query=query)
    from evals.runners import potion
    raw = potion.encode(texts, identity or potion.version())
    matrix = np.asarray(raw, dtype=np.float32)
    if matrix.shape != (len(texts), 256) or not np.isfinite(matrix).all():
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
    model = QWEN if qwen == QWEN else Q4
    cases = [c for c in cases if c['split'] == split]
    if qwen:
        version = local_digest(model)
    else:
        from evals.runners import potion
        version = potion.version()
    with snapshot(revisions, False) as (_, mapping, _):
        with engine.database() as db:
            rows = db.execute('SELECT id,body FROM chunks ORDER BY id').fetchall()
        spans = [mapping[row['id']] for row in rows]
        texts = [row['body'] for row in rows]
    start = perf_counter()
    vectors = np.concatenate([embed(texts[i:i+8], qwen, identity=version) for i in range(0, len(texts), 8)])
    build_ms = (perf_counter() - start) * 1000
    results = []
    for case in cases:
        start = perf_counter()
        query = embed([case['question']], qwen, query=True, identity=version)[0]
        record = rank(case, spans, vectors, query)
        record['ms'] = round((perf_counter() - start) * 1000, 3)
        results.append(record)
    if version != (local_digest(model) if qwen else potion.version()):
        raise RuntimeError('Model changed during evaluation')
    return dict(**meta, split=split, encoder=model if qwen else potion.name, digest=version,
                instruction=INSTRUCTION if qwen else None, dimensions=vectors.shape[1],
                engine_sha256=sha(Path(engine.__file__).read_bytes()), chunks=len(texts),
                build_ms=round(build_ms, 3), summary=describe(results), cases=results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', choices=['potion', 'qwen', 'q4'], required=True)
    parser.add_argument('--split', choices=['dev', 'holdout'], default='dev')
    args = parser.parse_args()
    print(json.dumps(run(args.split, {'q4': Q4, 'qwen': QWEN, 'potion': False}[args.model]), ensure_ascii=False, allow_nan=False))
