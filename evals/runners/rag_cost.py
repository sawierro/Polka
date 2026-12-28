"""Profile retrieval on a read-only SQLite snapshot. Never print library text or queries."""
import argparse
from contextlib import closing
import sqlite3
from time import perf_counter
import json

import engine


def timed(fn, *args):
    start = perf_counter()
    value = fn(*args)
    return value, round(1000*(perf_counter()-start), 2)


def measure(questions, staging):
    model = engine.embedding_version()
    if not model:
        raise ValueError('Установите локальную модель поиска.')
    with closing(sqlite3.connect(engine.DB.as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        if staging:
            db.execute('CREATE TEMP VIEW vec AS SELECT * FROM main.vec_stage')
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        count = engine.vector_count(db, model)
        if not count:
            raise ValueError('В выбранном индексе нет векторов этой модели.')
        for question in questions:
            engine.query_vector.cache_clear()
            _, lexical = timed(engine.lexical, db, question, [])
            _, terms = timed(engine.term_hits, db, question, [])
            _, encoding = timed(engine.query_vector, model, question)
            first, scan = timed(engine.vector_search, db, question, [], model)
            repeat, warm = timed(engine.vector_search, db, question, [], model)
            if first != repeat:
                raise RuntimeError('Порядок кандидатов изменился')
            print(json.dumps(dict(model=model, staging=staging, chunks=count, lexical_ms=lexical,
                                  terms_ms=terms, encode_ms=encoding, scan_ms=scan,
                                  repeat_ms=warm, candidates=len(first))), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', action='store_true', help='Проверить неполный индекс во временном представлении')
    args = parser.parse_args()
    measure(['Что такое электрический ток?', 'Какие методы исследования применяют в науке?',
             'Что такое температура?'], args.stage)
