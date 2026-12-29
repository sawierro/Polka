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

    def test_bf16_documents_q4_queries(self):
        self.check_pair('BF16', transfer.semantic.BF16_PREFIX)

    def test_f16_documents_q4_queries(self):
        self.check_pair('F16', transfer.semantic.F16_PREFIX)

    def check_pair(self, precision, prefix):
        import engine
        remote = [dict(name='other:latest', digest='c'*64,
                       details={'family': 'qwen3', 'quantization_level': precision})]
        local = [dict(name=transfer.semantic.NAME, digest='a'*64,
                      details={'family': 'qwen3', 'quantization_level': 'Q4_K_M'})]
        info = {'general.basename': 'Qwen3-Embedding', 'qwen3.embedding_length': 4096,
                'qwen3.block_count': 36}

        def request(endpoint, body=None):
            return {'models': remote} if endpoint == 'tags' else {'model_info': info}

        version = transfer.semantic.version(remote, name='other:latest', quantization=None)
        profile = transfer.document_profile(version, request)
        self.assertTrue(profile.startswith(prefix))
        info['general.basename'] = 'another encoder'
        self.assertEqual(transfer.document_profile(version, request), version)
        self.db.execute('UPDATE chunks SET vec=?', (self.vector.tobytes(),))
        self.db.commit()
        transfer.export(self.db, profile, self.path)
        with self.assertRaises(ValueError):
            transfer.paired_profile(self.path, [])
        paired = transfer.paired_profile(self.path, local)
        with self.db:
            self.assertEqual(transfer.restore(self.db, paired, self.path), 2)
        self.assertEqual(engine.vector_count(self.db, paired), 2)
        with patch.object(engine, 'imported_encoder', return_value=paired), patch.object(engine.encoder, 'encode') as encode:
            self.assertEqual(engine.current_encoder(local), paired)
            self.assertIsNone(engine.current_encoder([dict(local[0], digest='b'*64)]))
            engine.make_vectors(['тест'], True)
            encode.assert_called_once_with(['тест'], query=True, name=transfer.semantic.NAME)
            with self.assertRaises(ValueError):
                engine.make_vectors(['книга'])
        data = bytearray(self.path.read_bytes())
        data[len(transfer.BF16_MAGIC)] ^= 1
        self.path.write_bytes(data)
        with self.assertRaises(ValueError):
            transfer.paired_profile(self.path, local)

    def test_nan_split_and_retry(self):
        attempts = []
        def request(endpoint, body):
            inputs = body['input']
            attempts.append(inputs)
            if 'два' in inputs and body['options'].get('num_batch') != 32:
                raise RuntimeError('failed to encode response: json: unsupported value: NaN')
            return {'model': 'model', 'embeddings': [
                np.roll(self.vector, int(text == 'два')).tolist() for text in inputs]}

        batch = [(1, 'один'), (7, 'два')]
        result = transfer.encode_batch(batch, 'model', request)
        self.assertEqual(result.argmax(axis=1).tolist(), [0, 1])
        self.assertEqual(attempts, [['один', 'два'], ['один'], ['два'], ['два'], ['два']])
        with self.assertRaisesRegex(ValueError, 'фрагмента 7'):
            transfer.encode_batch(batch[1:], 'model', self.fail_nan)
        with self.assertRaisesRegex(RuntimeError, 'GPU'):
            transfer.encode_batch(batch, 'model', unittest.mock.Mock(side_effect=RuntimeError('GPU')))

    @staticmethod
    def fail_nan(endpoint, body):
        raise RuntimeError('json: unsupported value: NaN')
