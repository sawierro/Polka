import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
from index_progress import Pace, render, snapshot


class Monitor(unittest.TestCase):
    def test_read_only_rebuild_then_publish(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.multiple(engine, STATE=root, BOOKS=root/'books', DB=root/'db.sqlite'):
                with self.assertRaises(sqlite3.OperationalError):
                    snapshot('new')
                self.assertFalse(engine.DB.exists())
                engine.init()
                with engine.database() as db:
                    db.execute("INSERT INTO books(id,path) VALUES(1,'sample.txt')")
                    db.executemany("INSERT INTO chunks(id,book,body) VALUES(?,1,'text')", [(1,), (2,)])
                    db.execute("INSERT INTO vec SELECT id,'old',zeroblob(1024) FROM chunks")
                    db.execute("INSERT INTO vec_stage VALUES(1,'new',zeroblob(?))", (engine.encoder.BYTES,))
                    db.execute("INSERT INTO vec_stage VALUES(2,'new',zeroblob(1024))")
                self.assertEqual(snapshot('new'), (1, 2, 1, 'vec_stage'))
                self.assertIsNone(snapshot(None)[2])
                with engine.database() as db:
                    db.execute('DELETE FROM vec_stage')
                    db.execute("UPDATE vec SET model='new',vec=zeroblob(?)", (engine.encoder.BYTES,))
                self.assertEqual(snapshot('new'), (1, 2, 2, 'vec'))

    def test_eta_resets_and_stall(self):
        pace = Pace()
        pace.update(0, 0, 120)
        self.assertIn('0 ч 01 мин', pace.update(60, 60, 120))
        pace.update(140, 60, 120)
        self.assertIn('Нет прироста', pace.update(241, 60, 120))
        self.assertIn('Измеряю', pace.update(245, 60, 140))
        self.assertIn('Измеряю', pace.update(300, 10, 140))
        self.assertIn('Индекс готов', render((1, 140, 140, 'vec'), pace, 320, 80))
        self.assertIn('Ожидание публикации', render((1, 140, 140, 'vec_stage'), pace, 320, 80))
