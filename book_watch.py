"""Poll supported files without opening each book on every scan."""
import threading
import json
import engine as e


class BookWatcher:
    def __init__(self,interval=2):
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

    def run(self):
        while not self.stop.is_set():
            try:
                self.scan()
            except Exception as exc:
                e.progress(error=("Проверка папки books: "+str(exc))[:320])
            self.stop.wait(self.interval)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join()
        e.progress(waiting=0)
