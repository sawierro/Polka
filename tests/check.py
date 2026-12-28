"""Run: python tests/check.py. Uses a temporary library and a simulated Ollama."""
import sys,json,unittest,tempfile,zipfile,threading,shutil,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
allowed_ports=set()


def guard(event,args):
    if event=='socket.connect':
        if args[1] not in allowed_ports:
            raise AssertionError('Unexpected connection')
    if event=='socket.getaddrinfo' and (args[0],args[1]) not in allowed_ports:
        raise AssertionError('Unexpected address lookup')
    if event in ('os.system','subprocess.Popen'):
        raise AssertionError('Unexpected executable launch')


if __name__=='__main__':
    sys.addaudithook(guard)

import engine as e, app, readers
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import urllib.request,urllib.error

class ExampleService(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def reply(self,r):
        b=json.dumps(r).encode();self.send_response(200);self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
    def do_GET(self):
        self.reply({'models':[{'name':e.EMBED,'digest':'test-1'},{'name':e.CHAT,'digest':'test-2'}]})
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path=='/api/chat':
            assert body['stream'] is False
            data=json.loads(body['messages'][1]['content'])
            if 'claims' in data:
                self.reply({'done':True,'done_reason':'stop','message':{'role':'assistant','content':json.dumps(
                    {'checks':[{'id':claim['id'],'verdict':'supported'} for claim in data['claims']]})}})
                return
            assert data['passages'][0]['id']==1
            self.reply({'done':True,'done_reason':'stop','message':{'role':'assistant','content':json.dumps({'facts':[{'text':'Тест ответа.','source':1,'quote':data['passages'][0]['text']}]})}})

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        path=Path(self.tmp.name)
        import offline
        from array import array
        from unittest.mock import patch
        def vectors(texts,query=False):
            return [array('f',[0,1]) if 'маскировка' in x.lower() else array('f',[1,0]) for x in texts]
        (path/'dictionary.txt').write_text(
            'gradient descent = градиентный спуск\nsample variance = выборочная дисперсия\n'
            '[Биология и биохимия]\ncell = клетка\n[Программирование и данные]\ncell = ячейка\n',encoding='utf8')
        self.enterContext(patch.object(offline,'root',path))
        self.enterContext(patch.object(e,'term_index',e.build_term_index()))
        self.enterContext(patch.object(e,'make_vectors',side_effect=vectors))
        self.enterContext(patch.object(e.encoder,'BYTES',8))
        self.enterContext(patch('local_server.start'))
        self.enterContext(patch.object(e,'embedding_version',return_value='synthetic'))
        self.enterContext(patch.object(e,'models',return_value={e.EMBED:'synthetic',e.CHAT:'test-2'}))
        self.enterContext(patch.object(e,'OLLAMA','disabled://unplanned/'))
        e.BOOKS=path/'books';e.STATE=path/'data';e.DB=e.STATE/'test.sqlite3'
        e.init();e.cancel.clear()
        (e.BOOKS/"variance.txt").write_text("Выборочная дисперсия при добавлении наблюдения. Σ квадратов. Sample variance.",encoding="utf8")
        (e.BOOKS/"trial.txt").write_text("Ослепление и маскировка. Double blinding in a clinical trial.",encoding="utf8")
        e.index()
    def tearDown(self):
        self.tmp.cleanup()
    def test_hint_translation(self):
        from unittest.mock import patch
        import study
        source=r'How do P(A|B), \(H_0: \mu = 0\), −3,33, p = 4.61e-2 and 95% relate?'
        good=r'Как связаны P(A|B), \(H_0: \mu = 0\), −3,33, p = 4.61e-2 и 95%?'
        with patch.object(study,'generate',return_value=good):
            self.assertEqual(study.translate(source,'Russian',''),good)
        for bad in [good.replace('A|B','B|A'),good.replace('−',''),good.replace('95%','99%')]:
            with patch.object(study,'generate',return_value=bad):
                with self.assertRaises(ValueError):
                    study.translate(source,'Russian','')

    def test_scopes_and_notes(self):
        a=e.retrieval('Как меняется дисперсия при добавлении наблюдения?',[],False)
        self.assertIn('Σ',a['items'][0]['body'])
        b=e.retrieval('ослепление',[],False)
        self.assertIn('blinding',b['items'][0]['body'])
        self.assertFalse(e.retrieval('дисперсия',[b['items'][0]['book']],False)['items'])
        self.assertFalse(e.retrieval('перемежаемость',[],False)['items'])
        self.assertEqual(e.note(e.save(a,"op")),a)
        self.assertEqual(e.save(a,"op"),e.save(a,"op"))
        n=e.inventory()['total'];e.index();self.assertEqual(n,e.inventory()['total'])
        (e.BOOKS/b['items'][0]['path']).unlink();e.index()
        self.assertFalse(e.retrieval('ослепление',[],False)['items'])
    def test_terminology(self):
        import offline
        self.assertEqual(offline.matches("a cell","Биология и биохимия")["cell"],"клетка")
        self.assertEqual(offline.matches("a cell","Программирование и данные")["cell"],"ячейка")
        self.assertEqual(offline.matches("sample variance"),{"sample variance":"выборочная дисперсия"})
        self.assertFalse(offline.check_values("mean = 4.5","среднее = 4,5"))
        self.assertTrue(offline.check_values("x > 12","x < 15"))

    def test_translation_retrieval(self):
        (e.BOOKS/"calculus.txt").write_text("The gradient descent method minimizes a loss function.",encoding="utf-8")
        (e.BOOKS/"contents.txt").write_text("Contents\nGradient descent ........ 12\nGradient descent ........ 14",encoding="utf-8")
        e.index()
        r=e.retrieval("Как работает градиентный спуск?",[],False)
        self.assertEqual(r["items"][0]["path"],"calculus.txt")
        self.assertTrue(e.is_reference_list("a . . . . . 2\nb ....... 3"))

    def test_incremental_files(self):
        import index_new
        old=e.inventory()
        with e.database() as db:
            prior=db.execute("SELECT id FROM chunks ORDER BY id").fetchall()
        folder=e.BOOKS/"Две книги"
        folder.mkdir()
        path=folder/"Тест.md"
        path.write_text("Нейропластичность — изменение связей.",encoding="utf-8")
        self.assertEqual(index_new.update(),0)
        first=e.retrieval("нейропластичность",[],True)["items"][0]
        self.assertEqual(first["path"],"Две книги/Тест.md")
        self.assertEqual(e.inventory()["vectors"],old["total"]+1)
        self.assertEqual(index_new.update(),0)
        self.assertEqual(e.retrieval("нейропластичность",[],False)["items"][0]["id"],first["id"])
        path.write_text("Иммуноглобулин относится к белкам.",encoding="utf-8")
        self.assertEqual(index_new.update(),0)
        self.assertFalse(e.retrieval("нейропластичность",[],False)["items"])
        self.assertTrue(e.retrieval("иммуноглобулин",[],False)["items"])
        path.unlink()
        self.assertEqual(index_new.update(),0)
        self.assertFalse(e.retrieval("иммуноглобулин",[],False)["items"])
        e.index()
        with e.database() as db:
            self.assertEqual(prior,db.execute("SELECT id FROM chunks ORDER BY id").fetchall())

    def test_selected_files(self):
        self.assertGreaterEqual(len(e.inventory()["books"]),2)
        e.embed()
        a=next(book for book in e.inventory()["books"] if book["path"]=="trial.txt")
        for semantic in [False,True]:
            for q in ["ослепление","маскировка","дисперсия","sample variance"]:
                items=e.retrieval(q,[a["id"]],semantic)["items"]
                self.assertTrue(all(x["book"]==a["id"] for x in items))
                if semantic and q in ('ослепление','маскировка'):
                    self.assertTrue(items)
                if semantic and q=='sample variance':
                    # The old Potion threshold no longer filters the nearest in-scope hit.
                    self.assertEqual([x['matched'] for x in items], [['сходство']])
        self.assertFalse(e.retrieval("дисперсия",[1000000],True)["items"])

    def test_sync_books(self):
        from book_watch import BookWatcher
        def sync():
            monitor=BookWatcher()
            monitor.scan()
            monitor.scan()
            self.assertTrue(e.worker.acquire(timeout=30))
            e.worker.release()
            self.assertFalse(e.status["error"],e.status["error"])

        path=e.BOOKS/"Oldtitle.txt"
        path.write_text("Меридианы",encoding="utf-8")
        e.index()
        e.embed()
        original=e.retrieval("меридианы",[],False)["items"][0]
        path.write_text("Параллели",encoding="utf-8")
        sync()
        self.assertFalse(e.retrieval("меридианы",[],False)["items"])
        item=e.retrieval("параллели",[],False)["items"][0]
        self.assertEqual(item["book"],original["book"])
        folder=e.BOOKS/"География"
        folder.mkdir()
        target=path.rename(folder/"Newtitle.txt")
        sync()
        hit=e.retrieval("параллели",[],False)["items"][0]
        self.assertEqual(hit["id"],item["id"])
        self.assertEqual(hit["path"],"География/Newtitle.txt")
        with e.database() as db:
            self.assertEqual(db.execute("SELECT title FROM words WHERE rowid=?",(hit["id"],)).fetchone()[0],e.phrase("Newtitle"))
            self.assertTrue(db.execute("SELECT 1 FROM vec WHERE id=?",(hit["id"],)).fetchone())
        target.unlink()
        sync()
        self.assertFalse(e.retrieval("параллели",[],False)["items"])
        self.assertFalse(e.retrieval("параллели",[item["book"]],True)["items"])
        with e.database() as db:
            for table in ("vec","words","chunks"):
                self.assertFalse(db.execute(f"SELECT 1 FROM {table} WHERE rowid=?",(hit["id"],)).fetchone())

    def test_auto_index(self):
        from book_watch import BookWatcher
        e.embed()
        before=e.inventory()
        sub=e.BOOKS/"Папка"
        sub.mkdir()
        new=sub/"Первая.txt"
        new.write_text("Нейропластичность — изменение связей.",encoding="utf-8")
        monitor=BookWatcher()
        def finish():
            self.assertTrue(e.worker.acquire(timeout=30))
            e.worker.release()
            self.assertFalse(e.status["error"],e.status["error"])
        monitor.scan()
        self.assertFalse(e.worker.locked())
        new.write_text("Нейропластичность и синаптические связи.",encoding="utf-8")
        monitor.scan()
        self.assertFalse(e.worker.locked())
        monitor.scan()
        finish()
        after=e.inventory()
        self.assertEqual(after["total"],before["total"]+1)
        self.assertEqual(after["vectors"],after["total"])
        self.assertTrue(after["status"]["recent"])
        self.assertIn("Автоиндексация",after["status"]["message"])
        self.assertTrue(e.retrieval("нейропластичность",[],False)["items"])
        (sub/".part.pdf").write_bytes(b"partial")
        (sub/"Черновик.tmp").write_bytes(b"partial")
        new.unlink()
        second=sub/"Вторая.md"
        second.write_text("Космонавтика и ракеты",encoding="utf-8")
        e.worker.acquire()
        try:
            monitor.scan()
            monitor.scan()
            self.assertEqual(e.inventory()["total"],after["total"])
        finally:
            e.worker.release()
        monitor.scan()
        finish()
        self.assertEqual(len(e.inventory()["books"]),len(before["books"])+1)
        self.assertTrue(e.retrieval("космонавтика",[],False)["items"])
        self.assertEqual(e.inventory()["vectors"],e.inventory()["total"])
        last=e.status["finished"]
        monitor.scan()
        self.assertEqual(e.status["finished"],last)

    def test_formats(self):
        content='<FictionBook><body><section><title><p>Условная вероятность</p></title><p>Подбрасывание монеты</p></section></body></FictionBook>'
        (e.BOOKS/'text.fb2').write_text(content,encoding='utf-8')
        (e.BOOKS/'plain.txt').write_bytes('Исключение'.encode('cp1251'))
        with zipfile.ZipFile(e.BOOKS/'book.epub','w') as z:
            z.writestr('META-INF/container.xml','<container><rootfiles><rootfile full-path="Book/content.opf"/></rootfiles></container>')
            z.writestr('Book/content.opf','<package><manifest><item id="c" href="c.xhtml"/></manifest><spine><itemref idref="c"/></spine></package>')
            z.writestr('Book/c.xhtml','<html><body><h1>Пределы</h1><p>Непрерывность</p><script>hidden</script></body></html>')
        e.index()
        self.assertIn('Раздел 1',e.retrieval('монета',[],False)['items'][0]['loc'])
        self.assertIn('Пределы',e.retrieval('непрерывность',[],False)['items'][0]['loc'])
        self.assertFalse(e.retrieval('hidden',[],False)['items'])
        self.assertTrue(e.retrieval('исключение',[],False)['items'])
        self.assertEqual(len(e.inventory()['books']),5)
    def test_models(self):
        with ThreadingHTTPServer(('127.0.0.1',0),ExampleService) as http:
            allowed_ports.add(http.server_address)
            self.addCleanup(allowed_ports.discard,http.server_address)
            thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
            old=e.OLLAMA
            try:
                e.OLLAMA='http://127.0.0.1:%s/api/'%http.server_port
                e.embed();self.assertEqual(e.inventory()['vectors'],e.inventory()['total'])
                a=e.retrieval('маскировка',[],True)
                self.assertIn('blinding',a['items'][0]['body'])
                self.assertEqual(e.answer(a),'Тест ответа. [1]')
                e.index();self.assertEqual(e.inventory()['vectors'],e.inventory()['total'])
                (e.BOOKS/a['items'][0]['path']).unlink();e.index()
                self.assertEqual(e.inventory()['vectors'],e.inventory()['total'])
            finally:e.OLLAMA=old;http.shutdown()
    def test_http(self):
        with app.server() as http:
            allowed_ports.add(http.server_address)
            self.addCleanup(allowed_ports.discard,http.server_address)
            thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
            try:
                def post(path,key='bad',data=b'{}',headers={}):
                    req=urllib.request.Request('http://'+http.host+'/'+path,data=data,headers={'X-Shelf':key,**headers})
                    return json.loads(urllib.request.urlopen(req).read())
                with self.assertRaises(urllib.error.HTTPError) as error:post('state')
                self.assertEqual(error.exception.code,403)
                self.assertGreater(post('state',http.key)['total'],0)
                book=e.inventory()['books'][0]
                folders={'folders':[{'id':'p','files':[],'parent':'','name':'Math'},
                                    {'id':'s','files':[book['id']],'parent':'p','name':'Stats'}],'active':'s'}
                post('projects',http.key,json.dumps(folders).encode())
                self.assertEqual(post('projects',http.key),folders)
                workspace={'draft':'Text [1]','quotes':[{'book':book['id'],'original':'Example'}]}
                def desk(**kw):
                    return post('workspace',http.key,json.dumps(dict(folder='s',**kw)).encode())
                self.assertEqual(desk()['revision'],0)
                first=dict(changes=workspace,expected_revision=0,operation='one')
                self.assertEqual(desk(**first)['revision'],1)
                self.assertEqual(desk(**first)['revision'],1)
                with self.assertRaises(urllib.error.HTTPError) as conflict:
                    desk(changes={'draft':'lost'},expected_revision=0,operation='two')
                self.assertEqual(conflict.exception.code,409)
                self.assertEqual(json.load(conflict.exception)['data']['draft'],workspace['draft'])
                desk(changes={'turns':[{'text':'next'}]},expected_revision=1,operation='three')
                self.assertEqual(desk()['data']['draft'],workspace['draft'])
                self.assertEqual(desk()['data']['turns'][0]['text'],'next')
                with self.assertRaises(urllib.error.HTTPError):
                    desk(data={})
                self.assertEqual(post('workspace',http.key,b'{"folder":"p"}')['data'],{})
                with self.assertRaises(urllib.error.HTTPError):post('state',http.key,headers={'Origin':'https://example.org'})
                with self.assertRaises(urllib.error.HTTPError):post('import',http.key,b'test',{'X-Name':'../test.md'})
                q=post('search',http.key,json.dumps({'q':'дисперсия'}).encode())
                self.assertGreater(len(q['items']),0)
                from unittest.mock import patch
                with patch.object(e,'rerank',wraps=e.rerank) as sorter:
                    post('search',http.key,json.dumps(dict(q='дисперсия',reranking=True)).encode())
                    sorter.assert_called_once()
            finally:http.shutdown()
    def test_t01_loopback(self):
        from unittest.mock import patch
        requests=[]
        class Fixture(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def do_POST(self):
                requests.append(self.path)
                self.rfile.read(int(self.headers['Content-Length']))
                code, payload = self.server.case
                self.send_response(code)
                if code == 307:
                    self.send_header('Location', '/unexpected')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        with ThreadingHTTPServer(('127.0.0.1',0),Fixture) as server:
            allowed_ports.add(server.server_address)
            self.addCleanup(allowed_ports.discard,server.server_address)
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                with patch.object(e,'OLLAMA',f'http://127.0.0.1:{server.server_port}/'):
                    limit=24<<20
                    for code,payload in [(429,b''),(503,b''),(307,b''),(200,b'\xff'),(200,b'{"a":')]:
                        server.case=code,payload
                        with self.subTest(code=code,payload=payload), self.assertRaises(ValueError):
                            e.ollama('chat',{'model':'fixture'})
                    for delta in (-1,0,1):
                        server.case=200,b'{}'+b' '*(limit+delta-2)
                        if delta>0:
                            with self.assertRaises(ValueError):
                                e.ollama('chat',{})
                        else:
                            self.assertEqual(e.ollama('chat',{}),{})
                    self.assertEqual(requests,['/chat']*8)
            finally:
                server.shutdown()
                thread.join()

    def test_t02_search_limits(self):
        from unittest.mock import patch
        with app.server() as server, patch.object(e,'retrieval',wraps=e.retrieval) as search:
            allowed_ports.add(server.server_address)
            self.addCleanup(allowed_ports.discard,server.server_address)
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                for headers,body,status in [
                    ({'Host':'invalid'}, {}, 403), ({'Origin':'https://example.org'}, {}, 403),
                    ({'X-Shelf':''}, {}, 403), ({}, {'q':'ю'*749}, 200), ({}, {'q':'ю'*750}, 200),
                    ({}, {'q':'ю'*751}, 400), ({}, {'q':' '}, 400), ({}, {'ids':[True]}, 400),
                    ({}, {'ids':[1]*9999}, 200), ({}, {'ids':[1]*10000}, 200),
                    ({}, {'ids':[1]*10001}, 400), ({}, {'ids':[999999]}, 200),
                    ({}, {'ids':[], 'scoped':True}, 200)
                ]:
                    with self.subTest(headers=list(headers), fields=list(body), status=status):
                        search.reset_mock()
                        req=urllib.request.Request('http://'+server.host+'/search',
                            data=json.dumps(dict({'q':'variance'},**body)).encode(),
                            headers={'X-Shelf':server.key,**headers})
                        if status==200:
                            with urllib.request.urlopen(req,timeout=10) as response:
                                self.assertEqual(response.status,200)
                                result=json.load(response)
                            self.assertEqual(search.call_count,1)
                            if body.get('scoped') or body.get('ids')==[999999]:
                                self.assertEqual(result['items'],[])
                        else:
                            with self.assertRaises(urllib.error.HTTPError) as failure:
                                urllib.request.urlopen(req,timeout=10)
                            self.assertEqual(failure.exception.code,status)
                            search.assert_not_called()
            finally:
                server.shutdown()
                thread.join()
if __name__=='__main__':unittest.main(verbosity=2)
