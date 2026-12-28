"""Native file events with durable replay and explicit polling for network shares."""
import os
from pathlib import Path
import threading
import json
import engine as e


class BookWatcher:
    def __init__(self,interval=None):
        self.polling=interval is not None or bool(os.getenv('POLKA_POLL_SECONDS'))
        interval=float(interval or os.getenv('POLKA_POLL_SECONDS', '2'))
        if interval < 1:
            raise ValueError('Интервал наблюдения должен быть не меньше секунды')
        self.wake=threading.Event()
        self.observer=None
        self.lost=False
        self.inflight=0
        self.interval=interval
        self.stop=threading.Event()
        self.thread=threading.Thread(target=self.run,name="books-watch",daemon=True)
        self.previous=None
        self.submitted={}
        model = e.embedding_version()
        with e.database() as db:
            self.resume = bool(model and e.vector_count(db, model) !=
                               db.execute("SELECT count(*) FROM chunks").fetchone()[0])

    def scan(self):
        current={}
        for path in e.files():
            if self.stop.is_set():
                return
            stamp=e.file_stamp(path)
            if stamp is None:
                return
            current[path.relative_to(e.BOOKS).as_posix()]=stamp
        with e.database() as db:
            known={path:tuple(json.loads(stamp)) if stamp else None
                   for path,stamp in db.execute(
                       "SELECT path,stamp FROM books LEFT JOIN book_files ON books.id=book")}
        pending={k:v for k,v in current.items() if known.get(k)!=v}
        pending.update(dict.fromkeys(known.keys()-current.keys()))
        if e.cancel.is_set():
            pending={k:v for k,v in pending.items() if self.submitted.get(k,False)!=v}
        ready={k:v for k,v in pending.items()
               if self.previous is not None and self.previous.get(k)==v}
        self.previous=current
        # Surface the settling interval as well, even for small files which
        # can finish between two browser refreshes.
        e.progress(waiting=len(pending))
        if e.worker.locked() or self.stop.is_set():
            return
        if ready or (self.resume and not pending):
            try:
                e.launch("auto",ocr=True,candidates=ready)
            except ValueError:
                # A manual job may have acquired the worker since the scan.
                return
            e.progress(waiting=len(pending)-len(ready))
            self.submitted=ready
            self.resume=False

    def record(self, events):
        with e.database() as db:
            db.executemany('INSERT INTO library_events(path,kind) VALUES(?,?)',events)
        self.wake.set()

    def reconcile(self):
        self.record([('', 'rescan')])

    def event(self, event):
        if event.event_type not in ('created','modified','moved','deleted','closed'):
            return
        if event.is_directory:
            if event.event_type in ('moved','deleted','created'):
                self.reconcile()
            return
        changes=[]
        for path,kind in [(event.src_path, event.event_type),
                          (getattr(event,'dest_path',None),'publish')]:
            if not path:
                continue
            try:
                rel=Path(path).relative_to(e.BOOKS)
            except ValueError:
                continue
            if any(part.startswith('.') for part in rel.parts) or e.readers.suffix(rel) not in e.readers.EXT:
                continue
            changes.append((rel.as_posix(),kind))
        if changes:
            try:
                self.record(changes)
            except Exception:
                self.lost=True
                self.wake.set()

    def drain(self):
        if e.worker.locked() or self.stop.is_set():
            return
        with e.database() as db:
            if self.inflight:
                if not e.status['error'] and not e.cancel.is_set():
                    db.execute('DELETE FROM library_events WHERE seq<=?',(self.inflight,))
                self.inflight=0
            rows=db.execute('SELECT seq,path,kind FROM library_events ORDER BY seq').fetchall()
            if not rows and not self.resume:
                return
            known=dict(db.execute('SELECT path,signature FROM books'))
        root=e.BOOKS.stat()
        if not e.BOOKS.is_dir():
            raise OSError('Каталог книг недоступен')
        events={path:kind for _,path,kind in rows}
        if '' in events:
            current={p.relative_to(e.BOOKS).as_posix() for p in e.files()}
            paths=current | known.keys()
        else:
            paths=events.keys()
        ready={}
        waiting=0
        for name in paths:
            if not name or self.stop.is_set():
                continue
            path=e.BOOKS/name
            try:
                path.stat()
            except FileNotFoundError:
                if e.BOOKS.stat().st_dev!=root.st_dev:
                    raise OSError('Диск изменился')
                if name in known:
                    ready[name]=None
                continue
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(e.BOOKS.resolve()):
                continue
            stamp=e.file_stamp(path)
            if name in known and e.digest(path)==known[name]:
                continue
            if events.get(name) in ('publish','confirmed','closed'):
                if stamp and e.file_stamp(path)==stamp:
                    ready[name]=stamp
            else:
                waiting+=1
        e.progress(waiting=waiting)
        if waiting:
            e.progress(message='Подтвердите завершение копирования через IndexNew.cmd')
        if ready or self.resume:
            e.launch('auto',ocr=True,candidates=ready)
            self.inflight=rows[-1][0] if rows else 0
            self.resume=False
        elif rows:
            with e.database() as db:
                db.execute('DELETE FROM library_events WHERE seq<=?',(rows[-1][0],))

    def run(self):
        from watchdog.observers import Observer
        from watchdog.events import FileSystemEventHandler
        resync=True
        try:
            while not self.stop.is_set():
                self.wake.clear()
                try:
                    if not self.polling and (not self.observer or not self.observer.is_alive()
                            or any(not t.is_alive() for t in self.observer.emitters)):
                        if self.observer:
                            self.observer.stop()
                            self.observer.join()
                        handler=FileSystemEventHandler()
                        handler.on_any_event=self.event
                        self.observer=Observer()
                        self.observer.schedule(handler,str(e.BOOKS),recursive=True)
                        self.observer.start()
                        resync=True
                    if self.lost:
                        self.lost=False
                        resync=True
                    if resync or self.polling:
                        self.reconcile()
                        resync=False
                        self.wake.clear()
                    self.drain()
                except Exception as exc:
                    resync=True
                    e.progress(error=('Проверка папки books: '+str(exc))[:320])
                if not self.stop.is_set():
                    self.wake.wait(self.interval)
        finally:
            if self.observer:
                self.observer.stop()
                self.observer.join()

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join()
        e.progress(waiting=0)
