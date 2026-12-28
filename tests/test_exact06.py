import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np

import exact_search as x
import engine as e


class Exact(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(x.verified.cache_clear)
        self.enterContext(patch.multiple(e,ROOT=root,BOOKS=root/'books',STATE=root/'data',DB=root/'tmp.db'))
        self.enterContext(patch.object(e,'embedding_version',return_value='local'))
        e.init()
        e.cancel.clear()
        for i in range(3):
            (e.BOOKS/f'{i}.txt').write_text(f'Book {i} C++ x = a+b. Running tests.',encoding='utf8')
        e.index()
        with e.database() as db:
            v=np.zeros(e.encoder.DIMENSION,dtype='<f4')
            v[0]=1
            db.execute("INSERT INTO vec SELECT id,'local',? FROM chunks",(v.tobytes(),))

    def test_empty_query_and_raw_formula_match(self):
        with patch.object(e,'embedding_version',side_effect=AssertionError('unexpected model probe')):
            self.assertEqual(e.retrieval('    ',[1],True)['items'],[])
            self.assertFalse(e.retrieval('=a+b',[],True)['items'])
            self.assertEqual([x['book'] for x in e.retrieval('=x = a+b.',[1],True)['items']],[1])
        self.assertIn('как',x.words('как работает вектор'))
        self.assertIn('why',x.words('why does it work'))
        self.assertEqual(x.inflections('стали'),())

    def test_reject_bad_profiles(self):
        for matrix in ([[0,0]],[[1,2,3]],[[float('nan'),1]],[[float('inf'),0]]):
            with self.assertRaises(ValueError):
                x.normalize(matrix,2)

    def test_epoch_changes_after_vector_update(self):
        x.build(e)
        with e.database() as db:
            db.execute("UPDATE vec SET model='different' WHERE id=1")
            self.assertIsNone(x.active(db,e.STATE,'local'))

    def test_fts_coverage_is_checked_before_publication(self):
        with e.database() as db:
            db.execute("UPDATE unicode_words SET body='wrong' WHERE rowid=1")
        with self.assertRaises(ValueError):
            x.build(e)

    def test_retrieval_uses_matrix_then_degrades_to_lexical(self):
        name=x.build(e)
        vector=np.zeros(e.encoder.DIMENSION,dtype='<f4')
        vector[0]=1
        self.addCleanup(e.query_vector.cache_clear)
        e.query_vector.cache_clear()
        with patch.object(e,'make_vectors',return_value=[vector]) as encode:
            result=e.retrieval('Running',[2],True)
            self.assertEqual([x['book'] for x in result['items']],[2])
            self.assertIn('смысл',result['mode'])
            encode.assert_called_once()
            x.verified.cache_clear()
            path=e.STATE/'segments'/name/'dense'
            path.write_bytes(b'bad')
            fallback=e.retrieval('Running',[2],True)
            self.assertEqual([x['book'] for x in fallback['items']],[2])
            self.assertEqual(fallback['mode'],'По словам')
            self.assertIn('сегмент',fallback['warning'])

    def test_scoped_raw_and_unicode(self):
        with e.database() as db:
            self.assertEqual(x.lexical(db,'=C++',[1]),[1])
            self.assertEqual(x.lexical(db,'=C++',[]),[])
            self.assertEqual(x.lexical(db,'=C++',None),[])
            self.assertEqual(x.lexical(db,'=C+ +',[1]),[])
            self.assertEqual(x.lexical(db,'Running',[1]),[1])
            self.assertEqual(x.lexical(db,'run',[1]),[])
            self.assertEqual(x.lexical(db,'  ',None),[])
            self.assertEqual(x.lexical(db,'Running',[]),[])
            self.assertEqual(x.lexical(db,'физика',[2],{'физика':['running']}),[2])

    def test_matrix_order_scope_and_corruption(self):
        rng=np.random.default_rng(42)
        matrix=x.normalize(rng.normal(size=(500,16)),16)
        query=matrix[0].copy()
        matrix[1:19]=query
        keys=np.arange(500)[::-1]
        rows=np.column_stack((keys,keys%9,keys))
        for books in [None,[],[0],[1,3]]:
            expected=sorted(((-float(v@query),int(r[0])) for r,v in zip(rows,matrix)
                             if books is None or r[1] in books))
            self.assertEqual(x.scan(matrix,rows,query,books,12,block=7),[i for _,i in expected[:12]])
        with self.assertRaises(ValueError):
            x.scan(matrix,rows,np.zeros(16))

    def test_interrupted_publish_and_rollback(self):
        old=x.build(e)
        with patch.object(x,'publish',side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                x.build(e)
        with e.database() as db:
            self.assertEqual(db.execute("SELECT name FROM search_snapshot WHERE state='ready'").fetchone()[0],old)
        newer=x.build(e)
        self.assertNotEqual(newer,old)
        x.rollback(e,old)
        with e.database() as db:
            self.assertEqual(db.execute("SELECT name FROM search_snapshot WHERE state='ready'").fetchone()[0],old)

    def test_dictionary_updates_do_not_rebuild_documents(self):
        import offline
        with patch.object(offline,'root',e.STATE), e.database() as db:
            file=e.STATE/'dictionary.txt'
            epoch=db.execute('SELECT version FROM search_epoch').fetchone()[0]
            x.publish_dictionary(file,'уравнение = running'.encode())
            with self.assertRaises(UnicodeDecodeError):
                x.publish_dictionary(file,b'\xff')
            self.assertEqual(e.lexical(db,'уравнение',[1]),[1])
            file.write_text('уравнение = absent',encoding='utf8')
            self.assertEqual(e.lexical(db,'уравнение',[1]),[])
            self.assertEqual(db.execute('SELECT version FROM search_epoch').fetchone()[0],epoch)

    def test_model_drift_keeps_previous_generation(self):
        old=x.build(e)
        with patch.object(e,'embedding_version',side_effect=['local','changed']):
            with self.assertRaises(ValueError):
                x.build(e)
        with e.database() as db:
            self.assertEqual(db.execute("SELECT name FROM search_snapshot WHERE state='ready'").fetchone()[0],old)

    def test_literal_bypasses_semantic_expansion(self):
        with patch.object(e,'vector_search',side_effect=AssertionError('unexpected vector call')) as call:
            self.assertFalse(e.retrieval('=C++',[],True)['items'])
            self.assertEqual([r['book'] for r in e.retrieval('=C++',[2],True)['items']],[2])
            call.assert_not_called()

    def test_publish_invalidate_and_detect_corruption(self):
        name=x.build(e)
        with e.database() as db:
            matrix,ids=x.active(db,e.STATE,'local')
            self.assertEqual(x.scan(matrix,ids,matrix[0],k=2),[1,2])
            self.assertIsNone(x.active(db,e.STATE,'other'))
            del matrix,ids
            x.verified.cache_clear()
            file=e.STATE/'segments'/name/'dense'
            file.write_bytes(b'bad')
            with self.assertRaises(ValueError):
                x.active(db,e.STATE,'local')
            db.execute('DELETE FROM chunks WHERE id=1')
            self.assertIsNone(x.active(db,e.STATE,'local'))
            self.assertEqual(x.lexical(db,'Running',[1]),[])
