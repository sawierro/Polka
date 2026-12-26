import sqlite3
import unittest
from unittest.mock import patch

import engine
import excerpts
import synthesis


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE chunks(id INTEGER PRIMARY KEY, book, loc, page, body)')

    def test_sentence_crosses_pages(self):
        rows=[(1,1,'Стр. 4',4,'Предыдущий тезис. В выборке'),
              (2,1,'Стр. 5',5,'учитывают пары, а также'),
              (3,1,'Стр. 6',6,'полноту данных. Следующая тема.')]
        self.db.executemany('INSERT INTO chunks VALUES(?,?,?,?,?)',rows)
        item=dict(self.db.execute('SELECT * FROM chunks WHERE id=2').fetchone())
        expanded=excerpts.complete(self.db,item)
        self.assertEqual(expanded['body'].split(),'В выборке учитывают пары, а также полноту данных.'.split())
        self.assertEqual(expanded['loc'],'Стр. 4–6')

    def test_section_isolation(self):
        self.db.executemany('INSERT INTO chunks VALUES(?,?,?,?,?)',
           [(1,1,'A',0,'Другая глава'),(2,1,'B',0,'без точки'),(3,2,'B',0,'другая книга.')])
        item=dict(self.db.execute('SELECT * FROM chunks WHERE id=2').fetchone())
        self.assertEqual(excerpts.complete(self.db,item)['body'],'без точки')

    def test_all_sources(self):
        from contextlib import nullcontext
        import json
        items=[dict(path='Book',loc=str(i),body='Материал '+str(i)+' '+('текст. '*230)) for i in range(9)]
        seen=set()
        def fake(endpoint,request,timeout):
            parts=json.loads(request['messages'][1]['content'])['материалы']
            seen.update(part.split()[0] for part in parts if 'Материал' in part)
            return {'message':{'content':' '.join(part.split()[0] for part in parts)+' Обзор.'}}
        with patch.object(engine,'database',return_value=nullcontext()),patch.object(engine,'source_text',side_effect=lambda con,item:item),patch.object(engine,'models',return_value=[engine.CHAT]),patch.object(engine,'ollama',side_effect=fake):
            for mode in ('brief','full'):
                seen.clear()
                synthesis.compose({'items':items,'question':'Вопрос'},engine.CHAT,mode)
                self.assertEqual(seen,{f'[{n}]' for n in range(1,10)})


if __name__=='__main__':
    unittest.main()
