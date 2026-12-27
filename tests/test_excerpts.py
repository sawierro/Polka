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

        def fake(endpoint, request=None, timeout=None):
            if endpoint=='tags':return {'models':[{'name':engine.CHAT,'digest':'test'}]}
            data=json.loads(request['messages'][1]['content'])
            if 'parts' in data:
                seen.update(part['source'] for part in data['parts'])
                response={'notes':[{'id':part['id'],'quote':part['passage'][:12],
                                    'text':'Сводка фрагмента '+str(part['source']-1)+'.', 'topic':'Учебник'} for part in data['parts']]}
            elif 'claims' in data:
                response={'checks':[{'id':claim['id'],'verdict':'supported'} for claim in data['claims']]}
            elif 'subjects' in data:
                response={'sections':[{'heading':'Общий ход рассуждений',
                                       'ids':[note['id'] for note in data['subjects']]}]}
            elif 'position' in data:
                response={'paragraphs':[{'text':'Авторы раскрывают общий принцип через несколько примеров.',
                                         'ids':[note['id'] for note in data['evidence']]}]}
            else:
                response={'pairs':[]}
            return {'done':True,'done_reason':'stop','message':{'role':'assistant','content':json.dumps(response)}}

        with patch.object(engine,'database',return_value=nullcontext()),patch.object(engine,'source_text',side_effect=lambda con,item:item),patch.object(engine,'models',return_value=[engine.CHAT]),patch.object(engine,'ollama',side_effect=fake):
            for mode in ('brief','full'):
                seen.clear()
                output=synthesis.compose({'items':items,'question':'Вопрос'},engine.CHAT,mode)
                self.assertEqual(seen,set(range(1,10)))
                if mode=='brief':
                    self.assertEqual(len(output.splitlines()),5)
                    self.assertTrue(all(line.startswith('- ') for line in output.splitlines()))
                else:
                    self.assertTrue(all(f'[{i}]' in output for i in range(1,10)))
                    self.assertIn('### Общий ход рассуждений',output)
                    self.assertRegex(output,r'примеров\. \[1\] \[2\]')
                    self.assertNotIn('Подтверждение:',output)

    def test_longread_retries_unsupported_citations(self):
        group = [
            {'id':1,'source':1,'quote':'Время 5 минут.', 'idea':'Первый опыт.'},
            {'id':2,'source':2,'quote':'Время 7 минут.', 'idea':'Второй опыт.'},
        ]
        unsupported={'paragraphs':[{'ids':[1,2],'text':'Оба опыта заняли 99 минут.'}]}
        supported={'paragraphs':[{'ids':[1,2],'text':'Время отличалось: 5 и 7 минут.'}]}
        with patch.object(synthesis,'ask',side_effect=[unsupported,supported,{'checks':[{'id':0,'verdict':'supported'}]}]) as ask:
            result=synthesis.chapter_paragraphs(engine.CHAT,'Время','Опыт',group,'','complete',[],[])
        self.assertEqual(result,[('Время отличалось: 5 и 7 минут.',[1,2],[1,2])])
        self.assertEqual(ask.call_count,3)

    def test_bad_evidence_uses_literal_excerpt(self):
        part={'id':1,'source':1,'passage':'Результат скана: 30 минут. Строка OCR с ошибкой.'}
        bad={'notes':[{'id':1,'text':'Результат 99 минут.','quote':'не найдено','topic':'Время'}]}
        with patch.object(synthesis,'ask',return_value=bad) as ask:
            result=synthesis.review_batch(engine.CHAT,'Время',[part],True)[0]
        self.assertEqual(ask.call_count,2)
        self.assertTrue(result['extract'])
        self.assertIn('30 минут',result['text'])
        self.assertNotIn('99',result['text'])

    def test_discards_unconfirmed_comparisons_and_keeps_real_pair(self):
        notes=[
            {'id':1,'source':1,'quote':'У группы A среднее время ожидания было 30 минут.', 'topic':'Ожидание'},
            {'id':2,'source':2,'quote':'У группы A среднее время ожидания было 45 минут.', 'topic':'Ожидание'},
            {'id':3,'source':3,'quote':'Масса образца была 12 г.', 'topic':'Масса'},
        ]
        proposals={'pairs':[{'left':1,'right':3},{'left':1,'right':1},{'left':1,'right':2}]}
        with patch.object(synthesis,'ask',side_effect=[
            proposals, {'conflict':False,'text':''}, {'conflict':True,'text':'Источники дают 30 и 45 минут.'}
        ]) as ask:
            result=synthesis.differences(engine.CHAT,notes)
        self.assertEqual(result,[{'text':'Источники дают 30 и 45 минут.','ids':[1,2],'sources':[1,2]}])
        self.assertEqual(ask.call_count,3)


if __name__=='__main__':
    unittest.main()
