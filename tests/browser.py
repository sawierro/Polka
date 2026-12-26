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
        self.browser=playwright.chromium.launch(executable_path=shutil.which('chromium'))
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
        tab.set_default_timeout(5000)
        tab.on('pageerror',lambda e:self.errors.append(str(e)))
        tab.goto('http://'+self.server.host+'/#'+self.server.key)
        tab.locator('#modelSetupClose').click()
        tab.locator('#desk summary').first.click()
        expect(tab.locator('#pages')).to_contain_text('Цитаты')
        return tab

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
