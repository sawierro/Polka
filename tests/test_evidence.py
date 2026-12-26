import json
from contextlib import nullcontext
import unittest
from unittest.mock import patch
import engine
import synthesis


class Evidence(unittest.TestCase):
    def setUp(self):
        self.item=dict(path='book',loc='p',body='В группе A было 20 человек. В группе B было 99 человек.')
        self.result=dict(question='кто?',items=[self.item])
        self.enterContext(patch.object(engine,'database',return_value=nullcontext()))
        self.source=self.enterContext(patch.object(engine,'source_text',return_value=self.item))
        self.models=self.enterContext(patch.object(engine,'models',return_value=[engine.CHAT]))

    def test_numeric_claim_must_match_quote(self):
        fact=dict(source=1,text='В группе A было 99 человек.',quote='В группе A было 20 человек.')
        with patch.object(engine,'generate_local',return_value={'message':{'content':json.dumps({'facts':[fact]})}}):
            with self.assertRaises(ValueError):
                engine.answer(self.result)

    def test_fallback_rechecks(self):
        self.models.return_value=[]
        self.source.side_effect=ValueError('stale')
        with self.assertRaisesRegex(ValueError,'stale'):
            engine.answer(self.result)

    def test_summary_checks_quote(self):
        part=dict(id=1,source=1,passage=self.item['body'])
        note=dict(id=1,text='Было 99 человек.',quote='В группе A было 20 человек.',topic='Группа')
        with patch.object(synthesis,'ask',return_value={'notes':[note]}):
            self.assertTrue(synthesis.review_batch(engine.CHAT,'кто?',[part],False)[0]['extract'])

    def test_chapter_checks_quote(self):
        group=[dict(id=1,source=1,quote='Было 20 человек.',idea='Было 99 человек.')]
        with patch.object(synthesis,'ask',return_value={'paragraphs':[{'text':'Было 99 человек.','ids':[1]}]}):
            with self.assertRaises(ValueError):
                synthesis.chapter_paragraphs(engine.CHAT,'кто?','группа',group,'','complete',[],[])

    def test_co_citation_is_not_a_comparison(self):
        notes=[dict(id=i,source=i,book=i,text='Идея',quote='Цитата',topic='Тема') for i in [1,2]]
        comparison=dict(text='Время отличается.',ids=[1,2],sources=[1,2])
        with patch.object(synthesis,'plan_chapter',return_value=[('Тема',notes)]), \
             patch.object(synthesis,'differences',return_value=[comparison]), \
             patch.object(synthesis,'chapter_paragraphs',return_value=[('Результаты согласуются.',[1,2])]):
            chapter=synthesis.chapter(engine.CHAT,'Вопрос',notes)
            self.assertEqual(chapter.count('Время отличается.'),1)

    def test_503_is_not_a_summary(self):
        with patch.object(engine,'generate_local',side_effect=ValueError('503')):
            with self.assertRaises(ValueError):
                synthesis.compose(self.result,engine.CHAT,'brief')
