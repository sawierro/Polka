"""Local-only HTTP interface. Run with Python 3.11+."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import argparse, json, os, re, secrets, shutil, sys, tempfile, threading, time, webbrowser
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, unquote, quote
import engine as e
import readers
from llm import gateway, jobs

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def send_data(self,data,kind='application/json; charset=utf-8',code=200):
        if not isinstance(data,bytes):data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',kind)
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.send_header('Content-Length',str(len(data)))
        self.end_headers();self.wfile.write(data)
    def denied(self):
        return self.send_data({'error':'Сессия истекла. Открой ссылку из окна запуска.'},code=403)
    def authorized(self):
        if self.headers.get('Host')!=self.server.host:return False
        if self.headers.get('Origin') not in (None,'http://'+self.server.host):return False
        return secrets.compare_digest(self.headers.get('X-Shelf',''),self.server.key)
    def do_GET(self):
        if self.headers.get('Host')!=self.server.host:return self.denied()
        addr=urlsplit(self.path)
        paths={'/':('index.html','text/html'),'/help.js':('help.js','text/javascript'),'/app.js':('app.js','text/javascript'),'/reader.js':('reader.js','text/javascript'),'/cloud.js':('cloud.js','text/javascript'),'/style.css':('style.css','text/css')}
        if addr.path=='/favicon.ico':
            self.send_response(204)
            self.end_headers()
            return
        if addr.path in paths:
            name,kind=paths[addr.path]
            return self.send_data((e.ROOT/'ui'/name).read_bytes(),kind+'; charset=utf-8')
        if addr.path in ('/pdf','/source'):
            try:
                import reader
                query=parse_qs(addr.query);ticket=query['ticket'][0]
                bid,signature,expiry=self.server.tickets.pop(ticket)
                if expiry<time.monotonic():return self.denied()
                _,_,p=reader.book_path({'id':bid,'signature':signature})
                ext=readers.suffix(p)
                if addr.path=='/pdf' and ext!='.pdf':return self.denied()
                text=ext in ('.md','.markdown','.txt','.rst')
                mime=('application/pdf' if ext=='.pdf' else
                      'text/plain; charset=utf-8' if text else 'application/octet-stream')
                if text and p.stat().st_size>64<<20:return self.denied()
                original=readers.decode(p.read_bytes()).encode('utf-8') if text else None
                display='inline' if text or ext=='.pdf' else 'attachment'
                self.send_response(200);self.send_header('Content-Type',mime)
                self.send_header('X-Content-Type-Options','nosniff')
                self.send_header('Content-Disposition',display+"; filename*=UTF-8''"+quote(p.name,safe=''))
                self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer')
                self.send_header('Content-Length',str(len(original) if original is not None else p.stat().st_size))
                self.end_headers()
                if original is not None:
                    self.wfile.write(original)
                else:
                    with p.open('rb') as f:shutil.copyfileobj(f,self.wfile)
                return
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
                return
            except (KeyError,ValueError,OSError,InterruptedError):return self.denied()
        self.send_data({'error':'Страница не найдена'},code=404)
    def do_POST(self):
        with gateway.operation():
            self.handle_post()

    def handle_post(self):
        if not self.authorized():return self.denied()
        try:
            n=int(self.headers.get('Content-Length','0'))
            if self.path=='/import':
                if not 0<n<=512<<20:raise ValueError('Ограничение на импорт через браузер — 512 МБ на файл.')
                name=unquote(self.headers.get('X-Name',''))
                if not name or Path(name).name!=name or name.startswith('.') or re.search(r'[\\/:*?"<>|\x00-\x1f]',name) or readers.suffix(Path(name)) not in readers.EXT:
                    raise ValueError('Неподдерживаемое имя или формат файла.')
                path=e.BOOKS/name
                if path.exists():raise ValueError('Файл с таким именем уже есть: '+name)
                self.connection.settimeout(45)
                tmp=None
                try:
                    with tempfile.NamedTemporaryFile(dir=e.BOOKS,delete=False,prefix='.import-') as f:
                        tmp=Path(f.name)
                        while n:
                            block=self.rfile.read(min(n,1024*1024))
                            if not block:raise ValueError('Импорт прерван')
                            f.write(block);n-=len(block)
                    if path.exists():raise ValueError('Файл с таким именем уже есть')
                    os.rename(tmp,path)
                finally:
                    if tmp:tmp.unlink(missing_ok=True)
                return self.send_data({'ok':True,'path':path.name})
            limit=12<<20 if self.path=='/cloud' else 2<<20
            if not 0<n<limit:raise ValueError('Некорректный размер запроса')
            d=json.loads(self.rfile.read(n))
            if self.path=='/job':
                action=d['action']
                if action=='list':
                    return self.send_data({'jobs':jobs.listing()})
                if action in ('retry','result'):
                    route,payload=jobs.saved_input(d['operation'])
                    self.path=route
                    return self.send_data({'route':route,'detail':payload.get('detail'),'result':payload.get('result'),
                        'response':self.generate(d['operation'],payload,read_only=action=='result',
                                                 resume=action=='retry')})
                return self.send_data(jobs.control(d['operation'],action))
            if self.path in ('/answer','/synthesis','/chapter-rebuild','/explain','/tutor','/write','/exam','/tutor-query') or (
                    self.path=='/cloud' and d.get('action')=='run'):
                key=d.get('operation') or gateway.current.get().id
                return self.send_data(self.generate(key,d))
            with gateway.shared_budget(d.get('budget') if self.path=='/translate' else None):
                result,status=self.dispatch(d)
            self.send_data(result,code=status)
        except jobs.Stopped:
            self.send_data({'error':'Задание остановлено. Отправленный запрос мог израсходовать квоту.'},code=409)
        except jobs.Conflict as ex:
            self.send_data({'error':str(ex)},code=409)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as ex:
            code=gateway.current.get().id
            message=str(ex)[:450] if type(ex) is ValueError or isinstance(ex,gateway.Failure) else 'Не удалось выполнить операцию. Проверьте данные.'
            self.send_data({'error':message+' · '+code[:8],'operation':code,'status':getattr(ex,'status','INVALID')},code=400)

    def generate(self,key,data,read_only=False,resume=False):
        state=jobs.control(key,'status')['status'] if read_only or resume else None
        if read_only and state!='done':
            raise jobs.Conflict('Результат ещё не готов.')
        group=data.get('budget',key)
        if self.path=='/cloud':
            group=data.get('data',{}).get('budget',key)
        with gateway.shared_budget(group),jobs.claim(key,self.path,data) as job:
            if job.cached is not None:
                return job.cached
            if resume and state=='interrupted' and group is not None:
                gateway.continue_budget()
            with jobs.execution_slot(self.path,data,job):
                result,_=self.dispatch(data)
                if 'chapter' in result:
                    result['chapter_id']=key
                job.finish(result)
            return result

    def dispatch(self,d):
        if self.path in ('/help','/help-index'):
            import help_chat
            result=help_chat.catalog() if self.path=='/help-index' else help_chat.ask(d.get('question'))
        elif self.path=='/diagnostics':
            result={'events':gateway.diagnostics(d.get('operation'))}
        elif self.path=='/cloud':
            import cloud_cli
            result=cloud_cli.handle(self.server.cloud_dispatcher,d)
        elif self.path=='/tutor-query':
            import study
            result={'text':study.translate(d['question'],'English',d.get('glossary',''))}
        elif self.path in ('/explain', '/obsidian-config', '/obsidian-preview', '/obsidian-save'):
            import selection_tools
            action = {'/explain': selection_tools.explain, '/obsidian-config': selection_tools.vault_config,
                      '/obsidian-preview': selection_tools.preview, '/obsidian-save': selection_tools.save}
            result = action[self.path](d)
        elif self.path=='/exam' and d.get('action') in ('quiz','grade'):
            import exam
            result=exam.run(d)
        elif self.path=='/write':
            import study
            result={'text':study.write(d)}
        elif self.path=='/tutor':
            import study
            result=study.tutor(d)
        elif self.path=='/quote-location':
            with e.database() as db:
                db.execute('BEGIN')
                result=e.editions.quote_status(db,d)
        elif self.path=='/workspace-history':
            from workspace_store import history
            result=history(d)
        elif self.path=='/workspace':
            from workspace_store import workspace
            result,status=workspace(d)
            return result,status
        elif self.path=='/projects':
            project_file=e.STATE/'projects.json'
            if 'folders' in d:
                with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=project_file.parent,delete=False) as out:
                    json.dump(d,out,ensure_ascii=False)
                os.replace(out.name,project_file)
                result=d
            else:
                result=json.loads(project_file.read_text('utf8')) if project_file.exists() else {'folders':[]}
        elif self.path=='/state':result=e.inventory(probe_model=True)
        elif self.path=='/translate':
            import offline
            text=d['text']
            topic=d.get('topic','')
            result=offline.checked_translation(text,offline.translate(text,d.get('profile','general'),topic),topic)
        elif self.path=='/check-translation':
            import offline
            original=d['text']
            translated=d['translated']
            if not 0<len(original)<=750 or not 0<len(translated)<=5000:
                raise ValueError("Проверьте длину перевода")
            result=offline.checked_translation(original,translated,d.get('topic',''))
        elif self.path=='/topics':
            import offline
            result={'topics':list(offline.glossary()),'chrome':getattr(self.server,'chrome',False),
                    'glossary_version':offline.glossary_version()}
        elif self.path=='/model-setup':
            import model_setup
            result=model_setup.configure(d)
        elif self.path=='/models':
            import study
            result={'models':list(e.models()),'embed':e.EMBED,'chat':e.CHAT,'strong':e.STRONG}
            result['tutors']=study.available()
        elif self.path=='/index':e.launch('index',bool(d.get('ocr')));result={'ok':True}
        elif self.path=='/embed':e.launch('embed');result={'ok':True}
        elif self.path=='/cancel':e.cancel.set();result={'ok':True}
        elif self.path=='/search':
            q=d.get('q','').strip()
            if not q or len(q)>750:raise ValueError('Введи вопрос до 750 символов')
            ids=d.get('ids',[])
            if not isinstance(ids,list) or len(ids)>10000 or not all(type(x)==int and 0<x<2**63 for x in ids):raise ValueError('Некорректный список книг')
            result=e.retrieval(q,ids,bool(d.get('semantic')),scoped=d.get('scoped') is True,
                               reranking=d.get('reranking') is True)
        elif self.path=='/chapter-rebuild':
            import synthesis
            previous=jobs.chapter_result(d.get('chapter'))
            updated,chapter,coverage=synthesis.rebuild(previous['materials'],previous['chapter'],
                                                        d.get('section'),previous['model'])
            result=dict(answer=synthesis.render_chapter(chapter['sections'],chapter['conflicts']),
                        model=previous['model'],coverage=coverage,chapter=chapter,materials=updated)
        elif self.path in ('/answer','/synthesis'):
            import model_setup
            model=model_setup.model_for('summary',d.get('strong'))
            if self.path=='/answer':
                evidence=[]
                answer,used_model=e.answer_with_model(d['result'],model,evidence)
                result={'answer':answer,'model':used_model,'evidence':evidence}
            else:
                import synthesis
                coverage={}
                chapter={} if d['detail']=='full' else None
                result={'answer':synthesis.compose(d['result'],model,d['detail'],coverage,chapter),
                        'model':model,'coverage':coverage}
                if chapter is not None:
                    result.update(chapter=chapter,materials=d['result'])
        elif self.path=='/save':result={'id':e.save(d['result'],d.get('operation'))}
        elif self.path=='/note':result=e.note(int(d['id']))
        elif self.path=='/delete':
            with e.database() as con:con.execute('DELETE FROM notes WHERE id=?',(int(d['id']),))
            result={'ok':True}
        elif self.path=='/reader':
            import reader
            result=reader.handle(d)
        elif self.path=='/link':
            ticket=secrets.token_urlsafe(24)
            self.server.tickets={k:v for k,v in self.server.tickets.items() if v[2]>time.monotonic()}
            self.server.tickets[ticket]=(int(d['id']),d['signature'],time.monotonic()+60)
            result={'url':('/source' if d.get('original') is True else '/pdf')+'?ticket='+ticket}
        else:raise ValueError('Неизвестный запрос')
        return result,200


class LibraryServer(ThreadingHTTPServer):
    def serve_forever(self,poll_interval=0.5):
        from book_watch import BookWatcher
        self.monitor=BookWatcher()
        self.monitor.start()
        super().serve_forever(poll_interval)

    def server_close(self):
        # shutdown() may return before the serve_forever thread has unwound.
        # Join the monitor before signalling the active task, so it cannot enqueue more work.
        if hasattr(self,"monitor"):
            self.monitor.close()
            e.cancel.set()
            with e.worker:
                pass
        super().server_close()

def server():
    import cloud_cli
    e.init()
    jobs.recover_interrupted()
    http=LibraryServer(('127.0.0.1',0),Handler)
    http.host='127.0.0.1:'+str(http.server_port)
    http.key=secrets.token_urlsafe(32);http.tickets={}
    http.cloud_dispatcher=cloud_cli.Dispatcher()
    return http

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--index',action='store_true')
    parser.add_argument('--embed',action='store_true')
    parser.add_argument('--ocr',action='store_true')
    parser.add_argument('--chrome',action='store_true')
    a=parser.parse_args()
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(errors='replace')
    e.init()
    if a.index or a.embed:
        if a.index:e.index(a.ocr)
        if a.embed:
            import local_server
            local_server.start()
            e.embed()
        print(e.status['message']);return
    import local_server
    try:
        local_server.start()
    except (OSError,ValueError,RuntimeError) as error:
        print(f"Локальный Ollama недоступен: {error}. Поиск и облачные CLI доступны.",flush=True)
    with server() as http:
        url='http://'+http.host+'/#'+http.key
        print('Local Shelf  |  '+url,flush=True)
        print('Keep this window open. Ctrl+C to stop.',flush=True)
        http.chrome=a.chrome
        if a.chrome:
            import subprocess
            exe=e.ROOT/"models/stable/Chrome-bin/chrome.exe"
            subprocess.Popen([str(exe),"--user-data-dir="+str(e.STATE/"google-local"),
                              "--no-first-run","--no-default-browser-check",url])
        elif not a.no_browser:webbrowser.open(url)
        try:http.serve_forever()
        except KeyboardInterrupt:pass
if __name__=='__main__':main()
