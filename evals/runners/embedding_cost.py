"""Measure both local Qwen3 quantizations on identical warm queries and document batches."""
import argparse
import json
from time import perf_counter
from statistics import median

import engine
import semantic
from evals.runners import dense
from evals.runners.passages import dataset, snapshot


def measure(name):
    books, cases, hashes = dataset()
    questions = [c['question'] for c in cases if c['split'] == 'dev']
    with snapshot(books, False):
        with engine.database() as db:
            texts = [row['body'] for row in db.execute('SELECT body FROM chunks ORDER BY id')]
    identity = dense.local_digest(name)
    start = perf_counter()
    semantic.encode(['Тест'], query=True, name=name)
    first_ms = (perf_counter()-start)*1000
    active = next(m for m in engine.ollama('ps')['models'] if m['name'] == name)
    start = perf_counter()
    for i in range(0, len(texts), semantic.BATCH):
        semantic.encode(texts[i:i+semantic.BATCH], name=name)
    seconds = perf_counter() - start
    times = []
    for question in questions:
        start = perf_counter()
        semantic.encode([question], query=True, name=name)
        times.append((perf_counter()-start)*1000)
    if dense.local_digest(name) != identity:
        raise RuntimeError('Model changed')
    return dict(**hashes, model=name, digest=identity, manifest=active['digest'],
                size_bytes=active['size'], vram_bytes=active['size_vram'],
                context=semantic.CONTEXT, batch=semantic.BATCH, documents=len(texts),
                queries=len(times), first_ms=round(first_ms, 2), build_s=round(seconds, 3),
                p50_ms=round(median(times), 2), p95_ms=round(sorted(times)[(95*len(times)-1)//100], 2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', choices=['q4', 'q8'])
    args = parser.parse_args()
    print(json.dumps(measure(dense.Q4 if args.model == 'q4' else dense.QWEN), indent=2))
