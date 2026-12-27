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
             patch.object(synthesis,'chapter_paragraphs',return_value=[('Результаты согласуются.',[1,2],[1,2])]):
            chapter=synthesis.chapter(engine.CHAT,'Вопрос',notes)
            self.assertEqual(chapter.count('Время отличается.'),1)

    def test_503_is_not_a_summary(self):
        with patch.object(engine,'generate_local',side_effect=ValueError('503')):
            with self.assertRaises(ValueError):
                synthesis.compose(self.result,engine.CHAT,'brief')

    def test_rejects_generalization_even_when_quote_matches(self):
        fact=dict(source=1,text='Эффект одинаков во всех возрастах.',quote='Эффект был только у взрослых.')
        self.item['body']=fact['quote']
        with patch.object(engine,'generate_local',return_value={'message':{'content':json.dumps({'facts':[fact]})}}), \
             patch.object(synthesis,'ask',return_value={'checks':[{'id':0,'verdict':'partial'}]}) as verifier:
            self.assertIn('недостаточно данных',engine.answer(self.result))
        self.assertEqual(verifier.call_args.args[2]['claims'][0]['quotes'],[fact['quote']])

    def test_rebuild_keeps_unrelated_sections_and_previous_version(self):
        items=[dict(self.item,book=i,id=i,signature='1') for i in [1,2]]
        notes=[dict(id=i,source=i,book=i,quote='Цитата',text='Идея',topic='Тема') for i in [1,2]]
        sections=[dict(title=str(i),ids=[i],paragraphs=[dict(text='Старый текст',sources=[i])]) for i in [1,2]]
        structure=dict(sections=sections,notes=notes,conflicts=[])
        current=dict(items[0],signature='2',body='Обновлённый источник')
        def review(model,question,parts,full):
            return [{**part,'text':'Новый факт','quote':part['passage'],'topic':'Тема'} for part in parts]
        with patch.object(synthesis,'current_source',return_value=current), \
             patch.object(synthesis,'review_batch',side_effect=review), \
             patch.object(synthesis,'chapter_paragraphs',return_value=[('Новый текст',[1],[3])]) as generate, \
             patch.object(synthesis,'differences',return_value=[]):
            materials,new,_=synthesis.rebuild(dict(question='Вопрос',items=items),structure,0,engine.CHAT)
        self.assertEqual(generate.call_count,1)
        self.assertEqual(materials['items'][0]['signature'],'2')
        self.assertEqual(new['sections'][1],sections[1])
        self.assertEqual(sections[0]['paragraphs'][0]['text'],'Старый текст')
        self.assertEqual(new['sections'][0]['paragraphs'][0]['text'],'Новый текст')
