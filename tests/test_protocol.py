"""Offline cases from LLM-test-protocol §5. No real accounts or model weights."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import engine
from llm import gateway, jobs, validation


class TransportMatrix(unittest.TestCase):
    def test_t01_terminal_message(self):
        tags = {'models': [{'name': engine.CHAT, 'digest': 'fixture'}]}
        for endpoint, schema in [('chat', None), ('chat', 'json'),
                                 ('chat', {'type': 'object', 'properties': {}, 'required': []}), ('generate', None)]:
            request = {'model': engine.CHAT, 'stream': False}
            if schema:
                request['format'] = schema
            if endpoint == 'generate':
                request['raw'] = True
            field = 'content' if endpoint == 'chat' else 'response'
            good = dict(model=engine.CHAT, done=True, done_reason='stop')
            if endpoint == 'chat':
                good['message'] = dict(role='assistant', content='{}')
            else:
                good[field] = '{}'

            def send(reply):
                adapter = Mock(side_effect=[tags, reply])
                try:
                    return validation.local_call(adapter, endpoint, request, 1)
                finally:
                    self.assertEqual(adapter.call_count, 2)

            with patch.object(gateway, 'sent'):
                self.assertEqual(send(good), good)
                absent = good.copy()
                del absent['done']
                invalid = [absent, dict(good, done=False), dict(good, done_reason='length'),
                           dict(good, model='other'), dict(good, refusal='no'),
                           dict(good, tool_calls=['forbidden']), dict(good, error='error')]
                if endpoint == 'chat':
                    invalid.append(dict(good, message=dict(role='user', content='{}')))
                for value in [None, '', '  ', 7, []] + (['{'] if schema else []):
                    if endpoint == 'chat':
                        invalid.append(dict(good, message=dict(role='assistant', content=value)))
                    else:
                        invalid.append(dict(good, response=value))
                for reply in invalid:
                    with self.subTest(endpoint=endpoint, schema=schema, reply=reply):
                        with self.assertRaises(ValueError):
                            send(reply)

    def test_t03_independent_limits(self):
        for size, output, allowed in [(8000, 1000, 64), (8001, 1, 63), (1, 1001, 63)]:
            adapter = Mock(return_value='ok')
            with self.subTest(size=size, output=output), gateway.operation() as op:
                for _ in range(allowed):
                    gateway.call('stub', 'a' * size, 1, adapter, output=output)
                with self.assertRaises(gateway.Failure):
                    gateway.call('stub', 'a' * size, 1, adapter, output=output)
                self.assertEqual(adapter.call_count, allowed)
                self.assertEqual(gateway.diagnostics(op.id)[-1]['delivery'], 'NOT_SENT')
        with patch.object(gateway, 'monotonic', return_value=1800), gateway.operation(deadline=1800):
            with self.assertRaises(gateway.Failure):
                gateway.call('stub', 'a', 1, self.fail)

    def test_t03_byte_edges(self):
        for token in ('x', 'ю', '🙂', 'е\u0301'):
            request = dict(prompt=token, options=dict(num_predict=96, num_ctx=8192))
            size = len(json.dumps(request, ensure_ascii=False).encode()) + 128
            padding = 8192 - size - 96
            for delta in (-1, 0, 1):
                request['prompt'] = token + 'x' * (padding + delta)
                with self.subTest(token=token, delta=delta):
                    if delta > 0:
                        with self.assertRaises(ValueError):
                            gateway.reserve_local(request)
                    else:
                        self.assertEqual(sum(gateway.reserve_local(request)), 8192 + delta)

    def test_t05_resume_and_route_conflict(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(engine, 'DB', root/'test.db'))
        adapter = Mock(return_value='ok')
        with gateway.operation(), jobs.claim('restart', '/synthesis', {'detail':'full'}):
            for step in range(3):
                gateway.call('stub', str(step), 5, adapter)
        jobs.recover_interrupted()
        with self.assertRaises(jobs.Conflict):
            with jobs.claim('restart', '/answer', {'detail':'full'}):
                self.fail()
        with gateway.operation(), jobs.claim('restart', '/synthesis', {'detail':'full'}) as job:
            for step in range(4):
                self.assertEqual(gateway.call('stub', str(step), 5, adapter), 'ok')
            job.finish({'answer':'ok'})
        self.assertEqual(adapter.call_count, 4)
        with jobs.claim('restart', '/synthesis', {'detail':'full'}) as job:
            self.assertEqual(job.cached, {'answer':'ok'})

    def test_m08_segment_ids_and_retry(self):
        import study
        source = 'до 20 после'
        valid = [{'id': 2, 'text': 'after'}, {'id': 0, 'text': 'before'}]
        for rows in ([valid[0]], [valid[0], valid[0]], [valid[0], dict(id=9, text='bad')],
                     [valid[0], dict(id=True, text='bad')], valid + [{}],
                     [valid[0], dict(id=0, text='before 99')]):
            replies = [json.dumps({'segments': entries}) for entries in (rows, valid)]
            with self.subTest(rows=rows), patch.object(study, 'generate', side_effect=replies) as generate:
                self.assertEqual(study.translate(source, 'English', ''), 'before 20 after')
                self.assertEqual(generate.call_count, 2)
        with patch.object(study, 'generate', return_value='{}') as generate:
            with self.assertRaises(ValueError):
                study.translate(source, 'English', '')
            self.assertEqual(generate.call_count, 2)

    def test_m09_no_english_translation_and_history_window(self):
        import study
        history = [dict(input=str(i)*601, output=str(i)*901) for i in range(5)]
        for model in study.TUTORS:
            for check in (False, True):
                for level in '12345':
                    data = dict(model=model, english=False, original='Условие', history=history,
                                check=check, help=level, question='Мой шаг')
                    with self.subTest(model=model, check=check, level=level), \
                         patch.object(study, 'generate', return_value='{"hint":"Шаг?"}' if level=='4' else 'Шаг?') as generate, \
                         patch('hints.compose', return_value='Шаг?') as raw, \
                         patch.object(study, 'translate') as translate:
                        result = study.tutor(data)
                        use_raw = model in study.TUTORS[:2] and level in ('1','4')
                        self.assertEqual((raw.call_count, generate.call_count), (int(use_raw), int(not use_raw)))
                        translate.assert_not_called()
                        messages = (raw if use_raw else generate).call_args.args[0]
                        self.assertEqual([m['content'] for m in messages[1:-1]],
                                         [str(i)*n for i in range(2, 5) for n in (600, 900)])
                        self.assertIn('Условие', messages[-1]['content'])
                        self.assertTrue(result['warnings'])

    def test_m13_verdict_matrix(self):
        import exam
        quiz = dict(question='Когда?', reference='Зимой', criteria=['Период','Условие'], quote='Зимой')
        for verdict, score, correct, missing in [
            ('correct', 1, ['c1','c2'], []), ('partial', .5, ['c1'], ['c2']),
            ('incorrect', 0, [], ['c1','c2']), ('insufficient_evidence', None, [], []),
            ('ungradable', None, [], [])
        ]:
            grade = dict(verdict=verdict, score=score, correct_points=correct, missing_points=missing,
                         errors=['Ошибка'] if verdict=='incorrect' else [], feedback='Отзыв',
                         evidence=['quote_1'] if score is not None else [])
            with self.subTest(verdict=verdict):
                exam.validate_grade(grade, quiz)
                for change in (dict(score=True), dict(evidence=['quote_2']), dict(correct_points=['c3'])):
                    with self.assertRaises(ValueError):
                        exam.validate_grade(dict(grade, **change), quiz)

    def test_t04_local_queue_and_release_on_failure(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        entered, release, waiting = Event(), Event(), Event()
        second = Mock(return_value='second')
        request = dict(options=dict(num_ctx=8192, num_predict=40))

        def first(timeout):
            entered.set()
            self.assertTrue(release.wait(10))
            raise ValueError('fixture')

        def queued():
            waiting.set()
            return gateway.call('ollama', request, 10, second)

        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                active = pool.submit(gateway.call, 'ollama', request, 10, first)
                self.assertTrue(entered.wait(5))
                other = pool.submit(queued)
                self.assertTrue(waiting.wait(5))
                self.assertTrue(gateway.local_slot.locked())
                second.assert_not_called()
            finally:
                release.set()
            with self.assertRaisesRegex(ValueError, 'fixture'):
                active.result(timeout=5)
            self.assertEqual(other.result(timeout=5), 'second')
            second.assert_called_once()
            self.assertFalse(gateway.local_slot.locked())

    def test_m01_partial_and_damaged_vectors(self):
        from array import array
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(engine, STATE=root, BOOKS=root/'books', DB=root/'db.sqlite3'))
        self.enterContext(patch.object(engine, 'embedding_version', return_value='fixture'))
        self.enterContext(patch.object(engine, 'ollama', side_effect=ValueError('offline')))
        engine.init()
        for book in ('alpha', 'beta'):
            (engine.BOOKS/f'{book}.txt').write_text('Синтетический пример.', encoding='utf8')
        engine.index()
        with patch.object(engine, 'make_vectors', return_value=[array('f',[1,0])]) as encode:
            with engine.database() as db:
                db.execute("INSERT INTO vec SELECT id, 'fixture', ? FROM chunks ORDER BY id LIMIT 1",
                           (array('f',[1,0]).tobytes(),))
            for semantic in (False, True):
                encode.reset_mock()
                result = engine.retrieval('пример', [], semantic)
                self.assertEqual(encode.call_count, int(semantic))
                self.assertEqual({row['path'] for row in result['items']}, {'alpha.txt', 'beta.txt'})
                self.assertEqual(bool(result['warning']), semantic)
            with engine.database() as db:
                db.execute("UPDATE vec SET vec=?", (b'bad',))
            damaged = engine.retrieval('пример', [], True)
            self.assertTrue(damaged['warning'])
            self.assertEqual(damaged['mode'], 'По словам')
            self.assertEqual(len(damaged['items']), 2)
            for failure in (MemoryError('OOM'), RuntimeError('no CUDA')):
                encode.side_effect = failure
                fallback = engine.retrieval('пример', [], True)
                self.assertTrue(fallback['warning'])
                self.assertEqual(fallback['items'], damaged['items'])

    def test_m18_cold_concurrency_and_boundaries(self):
        import help_chat
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        help_chat.load.cache_clear()
        self.addCleanup(help_chat.load.cache_clear)
        manual = Mock()
        manual.lookup.return_value = []
        start = Barrier(4)

        def ask(index):
            start.wait(timeout=5)
            return help_chat.ask('Вопрос ' + str(index))

        with patch.object(help_chat, 'Manual', return_value=manual) as constructor:
            help_chat.catalog()
            for value in (None, [], 42, '', '  ', 'ю'*501):
                with self.assertRaises(ValueError):
                    help_chat.ask(value)
            self.assertEqual(help_chat.ask('!!!'), {'articles':[]})
            constructor.assert_not_called()
            with ThreadPoolExecutor(max_workers=4) as pool:
                self.assertEqual(list(pool.map(ask, range(4))), [{'articles':[]}]*4)
            for size in (499, 500):
                help_chat.ask('  ' + 'ю'*size + '  ')
            constructor.assert_called_once_with()
            self.assertEqual(manual.lookup.call_count, 6)

    def test_m18_catalog_after_bad_weights(self):
        import help_chat
        help_chat.load.cache_clear()
        self.addCleanup(help_chat.load.cache_clear)
        for error in (ImportError, FileNotFoundError, ValueError):
            with self.subTest(error=error), patch.object(help_chat, 'Manual', side_effect=error):
                with self.assertRaisesRegex(ValueError, 'potion'):
                    help_chat.ask('Как читать?')
                self.assertTrue(help_chat.catalog()['articles'])

class LocalModelRegressions(unittest.TestCase):
    def test_group_binding_precedes_verdict(self):
        import synthesis
        quote='В группе A было 20 человек. В группе B было 99 человек.'
        claims=[dict(id=i,text=f'В группе A было {n} человек.',quotes=[quote])
                for i,n in enumerate([99,20])]
        with patch.object(synthesis,'ask',return_value={'checks':[dict(id=1,verdict='supported')]}) as judge:
            self.assertEqual(synthesis.supported_claims(engine.CHAT,claims),{1})
            judge.assert_not_called()
            for claim in claims:
                claim['text']=claim['text'].replace('было','насчитывалось')
            self.assertEqual(synthesis.supported_claims(engine.CHAT,claims),{1})
            self.assertEqual(judge.call_args.args[2]['claims'],[claims[1]])
            self.assertEqual(judge.call_args.args[3]['properties']['checks']['items']['properties']['id']['enum'],[1])

    def test_exam_uses_criterion_ids(self):
        import exam
        import study
        from contextlib import nullcontext
        quote='В группе A было 20 человек.'
        quiz=dict(question='Сколько участников?',reference='20',criteria=['Размер группы'],quote=quote)
        with patch.object(engine,'database',return_value=nullcontext()), \
             patch.object(engine,'source_text',return_value={'body':quote}):
            for decision,expected in [('met',1),('missed',0),('ungradable',None),('insufficient_evidence',None)]:
                with patch.object(study,'generate',return_value=json.dumps(dict(c1=decision,feedback='Проверено'))):
                    grade=exam.run(dict(action='grade',quiz=quiz,source={},answer='Ответ'))
                    self.assertEqual(grade['score'],expected)
            with self.assertRaises(ValueError):
                exam.validate_quiz(dict(quiz,criteria=['Ответ одним словом','Укажите единицу измерения']),quote)

    def test_no_invented_source(self):
        import study
        with patch.object(study,'generate',return_value='По правилу [2]'):
            with self.assertRaisesRegex(ValueError,'источник'):
                study.tutor(dict(model=engine.CHAT,question='Проверь',english=False,help='2',sources=['Текст']))

    def test_raw_hint_after_truncation(self):
        import hints
        from llm.contracts import Failure, Status
        with patch.object(engine,'generate_local',side_effect=[
                Failure(Status.TRUNCATED,'limit'),dict(response='поможет проверить этот шаг')]) as call:
            result=hints.compose([dict(role='system',content=''),dict(role='user',content='Попытка')],'tutorrl:7b',True,False)
            self.assertEqual(call.call_count,2)
            self.assertTrue(result.endswith('?'))
