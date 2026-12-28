import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import semantic
from book_watch import BookWatcher


def model(digest='a' * 64):
    return dict(name=engine.EMBED, model=engine.EMBED, digest=digest,
                details=dict(family='qwen3', quantization_level='Q4_K_M'))


class Versions(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(engine, ROOT=root, BOOKS=root/'books',
                                         STATE=root/'data', DB=root/'data/test.db'))
        self.tags = [model()]
        self.api = self.enterContext(patch.object(engine, 'ollama', side_effect=self.reply))
        engine.init()
        engine.cancel.clear()
        self.addCleanup(engine.cancel.clear)
        for i in range(semantic.BATCH + 1):
            (engine.BOOKS/f'{i}.txt').write_text(f'Book {i} material', encoding='utf8')
        engine.index()

    def reply(self, endpoint, body=None, timeout=None):
        if endpoint == 'tags':
            return {'models': self.tags}
        self.assertEqual(endpoint, 'embed')
        return dict(model=engine.EMBED, embeddings=[[1.0] * semantic.DIMENSION for _ in body['input']])

    def test_requires_exact_local_profile(self):
        self.assertIn(engine.EMBED, engine.models())
        for entries in ([], [model(), model()], [dict(model(), remote_host='elsewhere')],
                        [dict(model(), name='qwen3-embedding:0.6b')],
                        [dict(model(), details=dict(family='qwen3', quantization_level='Q8_0'))],
                        [model('bad-digest')]):
            self.tags = entries
            self.assertIsNone(engine.embedding_version())
            self.assertNotIn(engine.EMBED, engine.models())
        with self.assertRaisesRegex(ValueError, 'InstallEmbedding'):
            engine.embed()
        self.assertFalse(BookWatcher().resume)
        result = engine.retrieval('material', [], True)
        self.assertEqual(result['mode'], 'По словам')
        self.assertIn('InstallEmbedding', result['warning'])

    def test_model_and_contract_change_identity(self):
        first = engine.embedding_version()
        self.tags = [model('b'*64)]
        self.assertNotEqual(first, engine.embedding_version())
        self.tags = [model()]
        with patch.object(semantic, 'INSTRUCTION', 'New query instruction'):
            self.assertNotEqual(first, engine.embedding_version())

    def test_interrupted_rebuild_resumes_without_reading_books(self):
        with engine.database() as db:
            db.execute("INSERT INTO vec SELECT id,'potion-multilingual-128M:v1',zeroblob(1024) FROM chunks")
        self.assertTrue(BookWatcher().resume)
        self.assertEqual(engine.inventory(probe_model=True)['vectors'], 0)
        self.assertEqual(engine.retrieval('material', [], True)['mode'], 'По словам')
        real = engine.make_vectors
        with patch.object(engine, 'make_vectors', side_effect=[real(['x']*semantic.BATCH), InterruptedError]):
            with self.assertRaises(InterruptedError):
                engine.embed()
        with engine.database() as db:
            self.assertEqual(db.execute('SELECT DISTINCT model FROM vec').fetchone()[0],
                             'potion-multilingual-128M:v1')
            self.assertEqual(db.execute('SELECT count(*) FROM vec_stage').fetchone()[0], semantic.BATCH)
        with patch.object(engine.readers, 'read', side_effect=AssertionError('unexpected OCR or parsing')), \
                patch.object(engine, 'make_vectors', wraps=real) as encode:
            engine.embed()
            self.assertEqual(encode.call_count, 1)
            self.assertEqual(len(encode.call_args.args[0]), 1)
        self.assertFalse(BookWatcher().resume)
        self.assertEqual(engine.inventory(probe_model=True)['vectors'], semantic.BATCH + 1)
        with engine.database() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM vec_stage').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT DISTINCT length(vec) FROM vec').fetchone()[0], 16384)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        self.assertEqual(engine.retrieval('материалы', [], True)['mode'], 'По словам и смыслу')

    def test_adding_a_book_only_encodes_its_new_chunks(self):
        engine.embed()
        with engine.database() as db:
            previous = dict(db.execute('SELECT id,vec FROM vec'))
        new = engine.BOOKS / 'new.txt'
        new.write_text('New research material for the library.', encoding='utf8')
        with patch.object(engine.readers, 'read', wraps=engine.readers.read) as read, \
                patch.object(engine, 'make_vectors', wraps=engine.make_vectors) as encode:
            engine.index(ocr=True)
            engine.embed()
            engine.index(ocr=True)
            engine.embed()
        self.assertEqual([call.args[0] for call in read.call_args_list], [new])
        with engine.database() as db:
            rows = db.execute('SELECT id,body FROM chunks ORDER BY id').fetchall()
            current = dict(db.execute('SELECT id,vec FROM vec'))
        self.assertEqual(len(current), len(previous) + 1)
        self.assertEqual([r['id'] for r in rows], sorted(current))
        self.assertTrue(previous.items() <= current.items())
        encode.assert_called_once_with([rows[-1]['body']])

    def test_watcher_addition_preserves_unpublished_vectors(self):
        engine.embed()
        self.tags = [model('b'*64)]
        real = engine.make_vectors
        with patch.object(engine, 'make_vectors', side_effect=[real(['x']*semantic.BATCH), InterruptedError]):
            with self.assertRaises(InterruptedError):
                engine.embed()
        new = engine.BOOKS / 'addition.txt'
        new.write_text('Additional material.', encoding='utf8')
        with engine.database() as db:
            staged = dict(db.execute('SELECT id,vec FROM vec_stage'))
        with patch.object(engine, 'make_vectors', wraps=real) as encode, \
                patch.object(engine.readers, 'read', wraps=engine.readers.read) as read:
            engine.index(ocr=True, candidates={new.name: engine.file_stamp(new)})
            with engine.database() as db:
                pending = [row[0] for row in db.execute(
                    'SELECT body FROM chunks WHERE id NOT IN (SELECT id FROM vec_stage) ORDER BY id')]
            engine.embed()
        self.assertEqual(len(pending), 2)
        encode.assert_called_once_with(pending)
        read.assert_called_once()
        self.assertEqual(read.call_args.args[0], new)
        with engine.database() as db:
            self.assertTrue(staged.items() <= dict(db.execute('SELECT id,vec FROM vec')).items())
            self.assertEqual(engine.vector_count(db, engine.embedding_version()), len(staged)+2)

    def test_model_change_during_batch_discards_it(self):
        def changed(texts):
            vectors = semantic.encode(texts)
            self.tags = [model('b'*64)]
            return vectors
        with patch.object(engine, 'make_vectors', side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'Модель изменилась'):
                engine.embed()
        with engine.database() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM vec').fetchone()[0], 0)

    def test_malformed_embeddings(self):
        for response in (dict(model='wrong'), dict(model=engine.EMBED, embeddings=[]),
                         *[dict(model=engine.EMBED, embeddings=[row])
                           for row in ([1.0]*256, [0.0]*4096, [float('nan')]*4096, ['1']*4096)]):
            with self.subTest(model=response['model']), patch.object(engine, 'ollama', return_value=response):
                with self.assertRaises(ValueError):
                    engine.make_vectors(['test'])

    def test_scope_and_negative_similarity(self):
        engine.embed()
        with engine.database() as db:
            book = db.execute('SELECT id FROM books ORDER BY id LIMIT 1').fetchone()[0]
            key = db.execute('SELECT id FROM chunks WHERE book=?', (book,)).fetchone()[0]
        vector = engine.make_vectors(['x'])[0]
        with patch.object(engine, 'make_vectors', return_value=[-vector]), engine.database() as db:
            self.assertEqual(engine.vector_search(db, 'x', [book], engine.embedding_version()), [key])

    def test_stage_rebuild_can_be_cancelled_before_publication(self):
        engine.embed()
        first = engine.embedding_version()
        self.tags = [model('b'*64)]
        real = engine.embedding_version
        def cancel_on_commit():
            if engine.status['count'] == semantic.BATCH:
                engine.cancel.set()
            return real()
        with patch.object(engine, 'embedding_version', side_effect=cancel_on_commit):
            with self.assertRaises(InterruptedError):
                engine.embed()
        with engine.database() as db:
            self.assertEqual(db.execute('SELECT DISTINCT model FROM vec').fetchone()[0], first)

    def test_scanned_page_reuses_text_and_preserves_pdf_reference(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock
        from PIL import Image

        file = engine.BOOKS / 'scan.pdf'
        Image.new('L', (960, 520), 255).save(file, format='PDF')
        recognize = Mock(return_value='Распознанная страница. Время наблюдения — полдень.')
        with patch.object(engine.readers, 'gpu_ocr_available', return_value=True), \
                patch.dict(sys.modules, scan_gpu=SimpleNamespace(recognize=recognize)):
            engine.index(ocr=True)
            original = engine.retrieval('полдень', [], False)['items'][0]
            engine.embed()
            found = engine.retrieval('полдень', [original['book']], True)['items'][0]
            recognize.assert_called_once()
        self.assertEqual((found['path'], found['page']), ('scan.pdf', 1))
        for field in ('id', 'signature', 'body'):
            self.assertEqual(found[field], original[field])
