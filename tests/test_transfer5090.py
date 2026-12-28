import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import transfer5090 as transfer


class TransferTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/transfer.RESULT
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE chunks(id INTEGER PRIMARY KEY, body TEXT, vec BLOB);
            INSERT INTO chunks VALUES(1,'один',NULL),(7,'два',NULL);
            CREATE TABLE vec(id INTEGER PRIMARY KEY, model TEXT, vec BLOB);
            CREATE TABLE vec_stage(id INTEGER PRIMARY KEY, model TEXT, vec BLOB);
            INSERT INTO vec VALUES(1,'old',X'00');
            CREATE TABLE chunk_passage(chunk_id INTEGER, passage_id INTEGER);
        """)
        self.vector = np.zeros(transfer.semantic.DIMENSION, dtype='<f4')
        self.vector[0] = 1

    def test_resume_and_import(self):
        with patch.object(transfer, 'gpu_check'), patch.object(transfer.semantic, 'version', return_value='model'), \
                patch.object(transfer.semantic, 'encode', return_value=[self.vector]) as encode:
            def request(endpoint):
                return {'models': []}

            with patch.object(transfer.semantic, 'BATCH', 1):
                encode.side_effect = [[self.vector], RuntimeError()]
                with self.assertRaises(RuntimeError):
                    transfer.calculate(self.db, 'model', request)
                encode.side_effect = None
                transfer.calculate(self.db, 'model', request)
                encode.assert_called_with(['два'], transport=request)
        transfer.export(self.db, 'model', self.path)
        with self.db:
            self.assertEqual(transfer.restore(self.db, 'model', self.path), 2)
        self.assertEqual(self.db.execute('SELECT id FROM vec ORDER BY id').fetchall(), [(1,), (7,)])

    def test_rollback(self):
        self.db.execute('UPDATE chunks SET vec=?', (self.vector.tobytes(),))
        self.db.commit()
        transfer.export(self.db, 'model', self.path)
        for failure in ('model', 'text', 'checksum'):
            with self.subTest(failure=failure):
                if failure == 'text':
                    self.db.execute("UPDATE chunks SET body='new' WHERE id=7")
                    self.db.commit()
                if failure == 'checksum':
                    self.db.execute("UPDATE chunks SET body='два' WHERE id=7")
                    self.db.commit()
                    self.path.write_bytes(self.path.read_bytes()[:-1])
                with self.assertRaises(ValueError), self.db:
                    transfer.restore(self.db, 'other' if failure == 'model' else 'model', self.path)
                self.assertEqual(self.db.execute('SELECT model FROM vec').fetchall(), [('old',)])
