"""Measure SQLite exact scan cost on synthetic vectors, excluding query encoding."""
import argparse
import json
from pathlib import Path
import sqlite3
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import numpy as np
import psutil

import engine
import semantic


def measure(path, count, repeats=20):
    rng = np.random.default_rng(41)
    query = rng.standard_normal(semantic.DIMENSION, dtype=np.float32)
    query /= np.linalg.norm(query)
    start = perf_counter()
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE chunks(id INTEGER PRIMARY KEY, book INTEGER)')
        db.execute('CREATE TABLE vec(id INTEGER PRIMARY KEY, model TEXT, vec BLOB)')
        db.executemany('INSERT INTO chunks VALUES (?,1)', ((i,) for i in range(count)))
        for offset in range(0, count, 512):
            batch = rng.standard_normal((min(512, count-offset), len(query)), dtype=np.float32)
            batch /= np.linalg.norm(batch, axis=1, keepdims=True)
            db.executemany('INSERT INTO vec VALUES (?, ?, ?)',
                           ((offset+i, semantic.NAME, row.tobytes()) for i, row in enumerate(batch)))
    db.close()
    build = perf_counter() - start
    times = []
    with (
        patch.object(engine, 'embedding_version', return_value=semantic.NAME),
        patch.object(engine, 'make_vectors', return_value=query[None, :]),
    ):
        with sqlite3.connect(path) as db:
            db.row_factory = sqlite3.Row
            for _ in range(1 + repeats):
                start = perf_counter()
                hits = engine.vector_search(db, 'synthetic', [], semantic.NAME)
                times.append((perf_counter() - start) * 1000)
                if len(set(hits)) != 150:
                    raise RuntimeError('Incomplete top 150')
        db.close()
    result = dict(chunks=count, dimensions=len(query), database_bytes=path.stat().st_size,
                build_seconds=round(build, 3), first_scan_ms=round(times[0], 3),
                repeats=repeats,
                process_peak_bytes=psutil.Process().memory_info().peak_wset)


    if repeats:
        result.update(p50_ms=round(median(times[1:]), 3),
                      p95_ms=round(sorted(times[1:])[(95*repeats + 99)//100 - 1], 3))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--million-only', action='store_true', help='One scan without percentiles')
    args = parser.parse_args()
    for size in ([1_000_000] if args.million_only else [10_000, 100_000, 300_000, 1_000_000]):
        with TemporaryDirectory(dir='data') as directory:
            print(json.dumps(measure(Path(directory) / 'scan.db', size, 0 if args.million_only else 20)), flush=True)
