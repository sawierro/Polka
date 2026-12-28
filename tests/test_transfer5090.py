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
                encode.assert_called_with(['два'], name='model', transport=request)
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

    def test_auto_bf16_and_query(self):
        import engine
        tags = [dict(name=name, digest=digit*64, details={'quantization_level': fmt})
                for name, digit, fmt in [('one:latest', 'a', 'Q4_K_M'), ('custom:latest', 'b', 'BF16')]]

        def request(endpoint, body=None):
            if endpoint == 'tags':
                return {'models': tags}
            return {'capabilities': ['embedding'], 'model_info': {'qwen3.embedding_length': 4096}}

        version = transfer.select_model(request)
        self.assertTrue(version.startswith('custom:latest:'))
        with patch.object(engine, 'imported_encoder', return_value=version), patch.object(engine.encoder, 'encode') as encode:
            self.assertEqual(engine.current_encoder(tags), version)
            self.assertIsNone(engine.current_encoder(tags[:1]))
            engine.make_vectors(['тест'], True)
            encode.assert_called_once_with(['тест'], query=True, name='custom:latest')

    def test_model_folder(self):
        with patch.object(transfer, 'ROOT', self.path.parent):
            folder = self.path.parent/'MODEL'/'nested'
            (folder/'manifests').mkdir(parents=True)
            (folder/'blobs').mkdir()
            self.assertEqual(transfer.find_models(), folder.resolve())
            file = folder/'arbitrary.GGUF'
            file.write_bytes(b'GGUFtest')
            self.assertEqual(transfer.supplied_model(), file)
            self.assertEqual(transfer.find_models(), self.path.parent/'worker-models')
