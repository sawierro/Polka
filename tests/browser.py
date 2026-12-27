"""Optional end-to-end checks with Playwright, synthetic books and loopback only."""
from pathlib import Path
import tempfile
import threading
import shutil
import sys
import unittest
from unittest.mock import patch
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
import engine
import offline
import workspace_store


class Browser(unittest.TestCase):
    def test_translation_in_another_tab(self):
        workspace_store.workspace(dict(folder='',expected_revision=0,operation='one',
            changes=dict(quotes=[dict(original='Source.',translation='A',path='test.txt',loc='1')])))
        a,b=self.tab(),self.tab()
        held=[]
        a.route('**/translate',lambda route:held.append(route))
        a.locator('#sheet').get_by_text('Перевести',exact=True).click()
        for _ in range(50):
            if held:break
            a.wait_for_timeout(50)
        self.assertTrue(held)
        b.locator('#sheet textarea').first.fill('B')
        expect(b.locator('#saveStatus')).to_have_text('Сохранено')
        held[0].fulfill(json={'text':'C','original_used':False})
        expect(a.locator('#sheet')).to_contain_text('Оставить моё')
        expect(a.locator('#saveStatus')).to_have_text('Сохранено')
        saved=workspace_store.workspace({'folder':''})[0]['data']['quotes'][0]
        self.assertEqual(saved['translation'],'B')
        self.assertEqual(saved['proposal']['text'],'C')
        a.locator('#sheet').get_by_text('Применить',exact=True).click()
        expect(a.locator('#saveStatus')).to_have_text('Сохранено')
        saved=workspace_store.workspace({'folder':''})[0]['data']['quotes'][0]
        self.assertEqual(saved['translation'],'C')
        self.assertEqual(saved['history'][-1]['translation'],'B')

    def test_attachment_once_and_tab_scope(self):
        import cloud_cli
        self.enterContext(patch.object(cloud_cli,'command_prefix',return_value=['fake']))
        invoke=self.enterContext(patch.object(cloud_cli,'invoke',return_value='OK'))
        cloud_cli.save_preferences({'providers':dict(summary='codex',tutor='local',explain='local')})
        a,b=self.tab(),self.tab()
        a.locator('#setup').click()
        a.locator('#openCloudSettings').click()
        a.locator('#cloudAttachments summary').click()
        a.locator('#cloudAttachmentTask').select_option('answer')
        a.locator('#cloudFiles').set_input_files(dict(name='sample.txt',mimeType='text/plain',buffer=b'only once'))
        a.locator('#cloudSettingsSave').click()
        expect(a.locator('#cloudSummary')).to_contain_text('sample.txt')
        b.reload()
        b.locator('#modelSetupClose').click()
        for tab in (b,a,a):
            tab.locator('#synth').check()
            tab.locator('#query').fill('Synthetic')
            tab.locator('#go').click()
            expect(tab.locator('#answer')).to_contain_text('OK')
            expect(tab.locator('#go')).to_be_enabled()
        self.assertEqual(['only once' in c.args[1] for c in invoke.call_args_list],[False,True,False])

    def test_compare_updates(self):
        (engine.BOOKS/'second.txt').write_text('Synthetic example. '*55,encoding='utf8')
        engine.index()
        tab=self.tab()
        tab.locator('#query').fill('Synthetic')
        compare=tab.locator('#compare')
        expect(compare).to_be_enabled(timeout=15000)
        compare.click(timeout=15000)
        rows=tab.locator('#answer tr')
        expect(rows).to_have_count(2)
        cards=tab.locator('#sources .source')
        second=rows.nth(1).locator('button').inner_text().split('] ')[1]
        cards.nth(1).get_by_text('Закрепить первым').click()
        expect(cards.first.locator('[aria-expanded]')).to_have_attribute('aria-expanded','false')
        expect(cards.nth(1).locator('[aria-expanded]')).to_have_attribute('aria-expanded','true')
        expect(rows.first.locator('button')).to_have_text('[1] '+second)
        cards.first.get_by_text('Исключить из ответа').click()
        expect(rows).to_have_count(2)
        expect(tab.locator('#summary')).to_be_visible()

    def test_empty_compare(self):
        tab=self.tab()
        tab.locator('#query').fill('zzzxxyyqqq')
        compare=tab.locator('#compare')
        expect(compare).to_be_enabled(timeout=15000)
        compare.click(timeout=15000)
        expect(tab.locator('#title')).to_have_text('Нет совпадений')
        expect(tab.locator('#summary')).to_be_hidden()

    def test_reader_enter(self):
        (engine.BOOKS/'long.txt').write_text('Synthetic book. '*500,encoding='utf8')
        engine.index()
        tab=self.tab()
        tab.get_by_label('Читать long.txt',exact=True).click()
        field=tab.locator('#readerPage')
        expect(field).to_be_enabled()
        requests=[]
        def intercept(route):
            data=route.request.post_data_json
            if data.get('action')=='page' and data.get('page')==2:
                requests.append(route)
                if len(requests)==1:
                    return
            route.fallback()
        tab.route('**/reader',intercept)
        field.fill('2')
        field.press('Enter')
        expect(field).to_be_disabled()
        requests[0].fulfill(status=503,json={'error':'Retry page'})
        expect(tab.locator('#readerStatus')).to_have_text('Retry page')
        self.assertEqual(len(requests),1)
        field.press('Enter')
        expect(field).to_be_enabled()
        expect(field).to_have_value('2')
        self.assertEqual(len(requests),2)

    def test_select_sources_before_generation(self):
        tab=self.tab()
        tab.locator('#synth').uncheck()
        tab.locator('#query').fill('Synthetic')
        tab.locator('#go').click()
        expect(tab.locator('#sources .source')).to_have_count(1)
        tab.get_by_text('Исключить из ответа',exact=True).click()
        expect(tab.locator('#generateSelected')).to_be_disabled()
        tab.get_by_text('Вернуть в ответ',exact=True).click()
        expect(tab.locator('#generateSelected')).to_be_enabled()

    def test_resume_quiz(self):
        import study,json
        attempts=[]
        def generate(messages,**kwargs):
            payload=json.loads(messages[-1]['content'])
            if 'topic' in payload:
                topic=payload['topic']
                attempts.append(topic)
                if len(attempts)==2:
                    raise ValueError('synthetic failure')
                return json.dumps(dict(question='Какой источник?',reference='Synthetic book',
                                       criteria=['Тип'],quote='Synthetic book.'))
            return json.dumps(dict(c1='met',feedback='Верно.'))
        self.enterContext(patch.object(study,'generate',side_effect=generate))
        tab=self.tab()
        tab.locator('#pages').get_by_text('Экзамен').click()
        tab.locator('textarea[placeholder^="Темы"]').fill('Synthetic\nbook\nSynthetic')
        start=tab.get_by_text('Создать или продолжить диагностику',exact=True)
        start.click()
        expect(tab.locator('#sheet')).to_contain_text('из 2')
        start.click()
        expect(tab.locator('#sheet')).to_contain_text('из 3')
        self.assertEqual(attempts,['Synthetic','book','Synthetic','book'])
        tab.get_by_text('Повторить сейчас',exact=True).first.click()
        tab.locator('textarea[placeholder="Ваш ответ"]').fill('Synthetic book')
        tab.get_by_text('Оценить ответ',exact=True).click()
        expect(tab.locator('#sheet')).to_contain_text('Верно.')
        expect(tab.locator('#saveStatus')).to_have_text('Сохранено')
        cards=workspace_store.workspace({'folder':''})[0]['data']['cards']
        self.assertEqual([c['topic'] for c in cards],['Synthetic','book','Synthetic'])
        self.assertEqual([c['level'] for c in cards],[1,0,0])

    def test_conflict_and_disk_error(self):
        a,b=self.tab(),self.tab()
        for tab in (a,b):
            tab.locator('#pages').get_by_text('Редактор').click()
        field='textarea[placeholder^="Черновик"]'
        a.locator(field).fill('alpha')
        expect(a.locator('#saveStatus')).to_have_text('Сохранено')
        messages=[]
        def keep_local(dialog):
            messages.append(dialog.message)
            dialog.accept()
        b.on('dialog',keep_local)
        b.locator(field).fill('beta')
        expect(b.locator('#saveStatus')).to_have_text('Сохранено')
        self.assertIn('alpha',messages[0])
        self.assertIn('beta',messages[0])
        with patch.object(workspace_store,'workspace',side_effect=OSError('private data')):
            b.locator(field).fill('gamma')
            expect(b.locator('#saveStatus')).to_contain_text('Не сохранено')
            expect(b.locator('#saveStatus')).not_to_contain_text('private data')
            expect(b.locator(field)).to_have_value('gamma')
        b.locator('#saveStatus button').click()
        expect(b.locator('#saveStatus')).to_have_text('Сохранено')
        self.assertEqual(workspace_store.workspace({'folder':''})[0]['data']['draft'],'gamma')

    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(engine,STATE=root,DB=root/'test.db',BOOKS=root/'books'))
        self.enterContext(patch.object(engine,'ollama',side_effect=ValueError('offline')))
        self.enterContext(patch.object(offline,'root',root))
        self.server=self.enterContext(app.server())
        engine.cancel.clear()
        (engine.BOOKS/'test.txt').write_text('Synthetic book.',encoding='utf8')
        engine.index()
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.shutdown)
        playwright=self.enterContext(sync_playwright())
        bundled=Path(__file__).resolve().parents[1]/'models/stable/Chrome-bin/chrome.exe'
        binary=shutil.which('chromium') or (str(bundled) if bundled.is_file() else None)
        self.browser=playwright.chromium.launch(executable_path=binary)
        self.addCleanup(self.browser.close)
        self.context=self.browser.new_context()
        self.errors=[]
        def intercept(route):
            if not route.request.url.startswith('http://'+self.server.host+'/'):
                self.errors.append('external request')
                return route.abort()
            return route.continue_()
        self.context.route('**/*',intercept)
        self.addCleanup(lambda:self.assertEqual(self.errors,[]))

    def tab(self):
        tab=self.context.new_page()
        tab.set_default_navigation_timeout(30000)
        tab.set_default_timeout(5000)
        tab.on('pageerror',lambda e:self.errors.append(str(e)))
        tab.goto('http://'+self.server.host+'/#'+self.server.key)
        tab.locator('#modelSetupClose').click(timeout=30000)
        tab.locator('#desk summary').first.click()
        expect(tab.locator('#pages')).to_contain_text('Цитаты')
        return tab

    def test_recover_summary_from_job_panel(self):
        import synthesis
        from llm import jobs
        materials=engine.retrieval('Synthetic book',[],False)
        payload=dict(operation='saved-summary',result=materials,detail='full')
        with jobs.claim('saved-summary','/synthesis',payload) as job:
            job.record(1,'first',{'notes':[]})
        jobs.recover_interrupted()

        def compose(result,model,detail,coverage,chapter):
            self.assertEqual(jobs.active.get().prior(1,'first'),{'notes':[]})
            chapter.update(sections=[dict(title='Глава')])
            return '### Глава\n\nВосстановленный текст.'

        with patch.object(synthesis,'compose',side_effect=compose):
            tab=self.tab()
            tab.locator('#generationJobs summary').click()
            expect(tab.locator('#generationJobList')).to_contain_text('Прервано')
            tab.get_by_role('button',name='Повторить с сохранённого шага').click()
            expect(tab.locator('#digestBody')).to_contain_text('Восстановленный текст.')
            expect(tab.locator('#digestBody')).to_contain_text('Пересобрать раздел')
            expect(tab.locator('#generationJobList')).to_contain_text('Готово')

    def test_help(self):
        import help_chat
        tab=self.tab()
        tab.set_viewport_size(dict(width=390,height=750))
        tab.locator('#helpOpen').click()
        log=tab.locator('#helpLog')
        expect(log).to_have_text('просто напиши что ты хочешь сделать')
        tab.locator('#helpTopics summary').click()
        tab.locator('#helpIndex').get_by_text('Облачные модели',exact=True).click()
        expect(log).to_contain_text('claude auth login')
        with patch.object(help_chat,'ask',return_value={'articles':[]}):
            tab.fill('#helpQuery','Как приготовить борщ?')
            tab.press('#helpQuery','Enter')
            expect(log).to_contain_text('Уточните')
        tab.click('#helpClear')
        expect(log.locator('section')).to_have_count(0)
        tab.keyboard.press('Escape')
        expect(tab.locator('#helpChat')).to_be_hidden()

    def test_two_tabs(self):
        a,b=self.tab(),self.tab()
        a.locator('#pages').get_by_text('Редактор').click()
        a.locator('textarea[placeholder^="Черновик"]').fill('Первая правка')
        expect(a.locator('#saveStatus')).to_have_text('Сохранено')
        b.locator('#pages').get_by_text('Репетитор').click()
        b.locator('#attempt').fill('Вторая правка')
        expect(b.locator('#saveStatus')).to_have_text('Сохранено')
        actual=workspace_store.workspace({'folder':''})[0]['data']
        self.assertEqual(actual['draft'],'Первая правка')
        self.assertEqual(actual['question'],'Вторая правка')

    def test_late_translation(self):
        workspace_store.workspace(dict(folder='',expected_revision=0,operation='one',
            changes=dict(quotes=[dict(original='Source.',translation='A',path='test.txt',loc='1')])))
        tab=self.tab()
        held=[]
        tab.route('**/translate',lambda route:held.append(route))
        tab.locator('#sheet').get_by_text('Перевести',exact=True).click()
        for _ in range(50):
            if held:break
            tab.wait_for_timeout(50)
        self.assertTrue(held)
        tab.locator('#sheet textarea').first.fill('B')
        held[0].fulfill(json={'text':'C','original_used':False})
        expect(tab.locator('#sheet')).to_contain_text('Оставить моё')
        expect(tab.locator('#saveStatus')).to_have_text('Сохранено')
        fresh=self.tab()
        expect(fresh.locator('#sheet textarea').first).to_have_value('B')
        fresh.locator('#sheet').get_by_text('Сравнить',exact=True).click()
        expect(fresh.locator('#sheet blockquote').last).to_have_text('C')


if __name__=='__main__':
    unittest.main()
