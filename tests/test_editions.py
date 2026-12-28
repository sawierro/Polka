import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import editions


class Editions(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(engine, ROOT=root, BOOKS=root/'books',
                                         STATE=root/'data', DB=root/'data/test.db'))
        engine.init()
        engine.cancel.clear()
        self.path = engine.BOOKS / 'example.txt'
        self.path.write_text('🙂 Original formula x² + y². ' + 'abc'*900, encoding='utf8')
        engine.index()

    def test_ranges_survive_revision_and_can_be_ambiguous(self):
        with engine.database() as db:
            rows = db.execute('SELECT body,span_id FROM chunks JOIN chunk_passage ON chunks.id=chunk_id '
                              'JOIN passage USING(passage_id) ORDER BY chunks.id').fetchall()
            self.assertGreater(len(rows), 1)
            for body, span in rows:
                self.assertEqual(editions.original(db, span), body)
            first = rows[0][0]
        self.path.write_text('Next page.\n'+first+'\n'+first, encoding='utf8')
        engine.index()
        with engine.database() as db:
            self.assertEqual(editions.original(db, rows[0][1]), first)
            self.assertEqual(len(editions.proposals(db, 1, first)), 2)
            self.assertEqual(editions.proposals(db, 1, 'deleted sentence'), [])
            self.assertEqual(db.execute('SELECT count(*) FROM revision').fetchone()[0], 2)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_utf16_and_old_link_without_silent_replacement(self):
        with engine.database() as db:
            row = db.execute("SELECT id,signature FROM books").fetchone()
            status = editions.quote_status(db, dict(book=row[0], original='Original', signature=row[1]))
            self.assertEqual(status['status'], 'verified')
            self.assertEqual(status['matches'][0]['start'], 2)
            self.assertEqual(editions.quote_status(db, dict(book=row[0], original='Original',
                                                          signature='old'))['status'], 'proposed')

    def test_search_reuses_only_query_encoding_for_one_model(self):
        with patch.object(engine, 'make_vectors', return_value=[[1]]) as encoder, \
                patch.object(engine, 'embedding_version', side_effect=['model-a','model-b']):
            self.addCleanup(engine.query_vector.cache_clear)
            engine.query_vector.cache_clear()
            for model in ['model-a','model-a','model-b']:
                engine.query_vector(model, 'question')
            self.assertEqual(encoder.call_count, 2)

    def test_generation_is_idempotent_and_requires_all_links(self):
        with engine.database() as db:
            editions.publish(db, 'test-model', 4096)
            editions.publish(db, 'test-model', 4096)
            self.assertEqual(db.execute('SELECT count(*) FROM generation').fetchone()[0], 1)
            db.execute('DELETE FROM chunk_passage')
            editions.publish(db, 'new-model', 4096)
            self.assertEqual(db.execute('SELECT count(*) FROM generation').fetchone()[0], 1)

    def test_verified_migration_is_repeatable_and_keeps_ids(self):
        with engine.database() as db:
            db.execute('DELETE FROM current_revision')
            db.execute('DELETE FROM chunk_passage')
            ids = db.execute('SELECT id FROM chunks').fetchall()
        self.assertEqual(editions.migrate(engine, 1), 'verified')
        self.assertEqual(editions.migrate(engine, 1), 'already')
        with engine.database() as db:
            self.assertEqual(db.execute('SELECT id FROM chunks').fetchall(), ids)
            self.assertEqual(db.execute('SELECT count(*) FROM passage').fetchone()[0], len(ids))

    def test_failed_reader_preserves_previous_snapshot(self):
        self.path.write_text('Changed.', encoding='utf8')
        with engine.database() as db:
            original = db.execute('SELECT span_id FROM passage LIMIT 1').fetchone()[0]
        with patch.object(engine.readers, 'read', side_effect=ValueError('OCR interrupted')):
            engine.index()
        with engine.database() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM current_revision').fetchone()[0], 0)
            self.assertIn('Original', editions.original(db, original))
