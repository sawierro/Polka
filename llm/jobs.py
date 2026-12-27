"""Durable operation IDs. Database transactions never span a model request."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import time
from threading import Lock

import engine

active = ContextVar('job', default=None)
LEASE = 1900
summary_slot = Lock()


class Stopped(RuntimeError):
    pass


class Conflict(ValueError):
    pass


@contextmanager
def transaction():
    with engine.database() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE IF NOT EXISTS generation_jobs(
            id TEXT PRIMARY KEY, route TEXT, fingerprint TEXT, status TEXT,
            generation INTEGER, expires REAL, result TEXT, delivery TEXT, calls INTEGER DEFAULT 0)''')
        db.execute('''CREATE TABLE IF NOT EXISTS generation_steps(
            job TEXT, step INTEGER, version TEXT, result TEXT, PRIMARY KEY(job,step,version))''')
        db.execute("""CREATE TABLE IF NOT EXISTS generation_inputs(
            id TEXT PRIMARY KEY REFERENCES generation_jobs(id) ON DELETE CASCADE,
            payload TEXT NOT NULL, updated REAL NOT NULL)""")
        yield db


def recover_interrupted():
    with transaction() as db:
        db.execute("""UPDATE generation_jobs SET status='interrupted',expires=0
            WHERE status IN ('waiting','running','paused')""")


def listing():
    with transaction() as db:
        return [dict(row) for row in db.execute("""SELECT j.id,j.route,j.status,j.delivery,j.calls,
            json_extract(i.payload,'$.result.question') AS question
            FROM generation_jobs j JOIN generation_inputs i USING(id)
            ORDER BY CASE WHEN j.status IN ('waiting','running','paused','interrupted','failed') THEN 0 ELSE 1 END,
                     i.updated DESC LIMIT 50""")]


def saved_input(key):
    with transaction() as db:
        row=db.execute("""SELECT j.route,i.payload FROM generation_jobs j
            JOIN generation_inputs i USING(id) WHERE j.id=?""",(key,)).fetchone()
        if not row or row[0]=='/cloud':
            raise ValueError('Для облака проверьте доставку и заново подтвердите отправку в исходном окне.')
        return row[0],json.loads(row[1])


def chapter_result(key):
    with transaction() as db:
        row=db.execute("""SELECT status,result FROM generation_jobs
            WHERE id=? AND route IN ('/synthesis','/chapter-rebuild')""",(key,)).fetchone()
        if not row or row[0]!='done':
            raise ValueError('Готовая версия главы не найдена.')
        result=json.loads(row[1])
        if not result.get('chapter'):
            raise ValueError('Для этой главы сначала выполните полную сборку.')
        return result


@contextmanager
def execution_slot(route, data, job):
    summary=route in ('/synthesis','/chapter-rebuild') or (route=='/cloud' and data.get('route')=='synthesis')
    if not summary:
        yield
        return
    with transaction() as db:
        db.execute("UPDATE generation_jobs SET status='waiting' WHERE id=? AND generation=? AND status='running'",
                   (job.key,job.generation))
    acquired=False
    try:
        while not acquired:
            job.check()
            acquired=summary_slot.acquire(timeout=.25)
        while True:
            job.check()
            with transaction() as db:
                if db.execute("""UPDATE generation_jobs SET status='running'
                    WHERE id=? AND generation=? AND status IN ('waiting','running')""",
                    (job.key,job.generation)).rowcount:
                    break
        yield
    finally:
        if acquired:
            summary_slot.release()


def control(key,action):
    if not isinstance(key,str) or not 1<=len(key)<=128:
        raise ValueError('Не задан идентификатор задания')
    with transaction() as db:
        if action=='cancel':
            db.execute("INSERT OR IGNORE INTO generation_jobs(id,status) VALUES(?,'cancelled')",(key,))
            db.execute("UPDATE generation_jobs SET status='cancelled' WHERE id=? AND status IN ('paused','running','waiting','interrupted')",(key,))
        elif action in ('pause','resume'):
            if action=='pause':
                db.execute("UPDATE generation_jobs SET status='paused' WHERE id=? AND status IN ('running','waiting')",(key,))
            else:
                db.execute("UPDATE generation_jobs SET status='running' WHERE id=? AND status='paused'",(key,))
        elif action!='status':
            raise ValueError('Неизвестная команда задания')
        row=db.execute('SELECT status,delivery,calls FROM generation_jobs WHERE id=?',(key,)).fetchone()
        return dict(row) if row else {'status':'waiting'}


@dataclass
class Job:
    key: str
    generation: int
    cached: object = None

    def check(self):
        while True:
            with engine.database() as db:
                row=db.execute('SELECT status,expires FROM generation_jobs WHERE id=? AND generation=?',
                               (self.key,self.generation)).fetchone()
            if not row or row[1]<time.time() or row[0] not in ('running','paused','waiting'):
                raise Stopped()
            if row[0]!='paused':
                return
            time.sleep(.25)

    def update(self,fields,params):
        with transaction() as db:
            changed=db.execute(f"""UPDATE generation_jobs SET {fields} WHERE id=? AND generation=?
                AND status IN ('running','waiting','paused') AND expires>=?""",(*params,self.key,self.generation,time.time()))
            if not changed.rowcount:
                raise Stopped()

    def prior(self,number,version):
        with engine.database() as db:
            row=db.execute("SELECT result FROM generation_steps WHERE job=? AND step=? AND version=?",
                           (self.key,number,version)).fetchone()
            return json.loads(row[0]) if row else None

    def record(self,number,version,result):
        with transaction() as db:
            changed=db.execute("""UPDATE generation_jobs SET delivery='CONFIRMED' WHERE id=? AND
                generation=? AND status IN ('running','paused') AND expires>=?""",(self.key,self.generation,time.time()))
            if not changed.rowcount:
                raise Stopped()
            db.execute("INSERT OR IGNORE INTO generation_steps VALUES(?,?,?,?)",
                       (self.key,number,version,json.dumps(result,ensure_ascii=False)))

    def finish(self,result):
        self.check()
        self.update("result=?,status='done',delivery='CONFIRMED'",(json.dumps(result,ensure_ascii=False),))


@contextmanager
def claim(key,route,data):
    if not isinstance(key,str) or not 1<=len(key)<=128:
        raise ValueError('Неверный ID операции')
    fingerprint={name:value for name,value in data.items() if name!='budget'}
    digest=hashlib.sha256(json.dumps([route,fingerprint],sort_keys=True).encode()).hexdigest()
    with transaction() as db:
        row=db.execute('SELECT * FROM generation_jobs WHERE id=?',(key,)).fetchone()
        if row and row['status']=='cancelled':
            raise Stopped()
        if row and digest!=row['fingerprint']:
            raise Conflict('Входные данные операции изменились.')
        if row and row['status']=='done':
            job=Job(key,row['generation'],json.loads(row['result']))
        else:
            if row and ((row['delivery']=='UNKNOWN' and route=='/cloud') or row['expires']>time.time()):
                raise Conflict('Запрос уже выполняется или мог быть отправлен. Проверьте статус.')
            generation=row['generation']+1 if row else 1
            db.execute("""INSERT INTO generation_jobs(id,route,fingerprint,status,generation,expires,delivery)
                VALUES(?,?,?,'running',?,?,'NOT_SENT') ON CONFLICT(id) DO UPDATE SET
                status='running',generation=excluded.generation,expires=excluded.expires""",
                (key,route,digest,generation,time.time()+LEASE))
            job=Job(key,generation)
            # Cloud input may contain one-shot attachments. Retain its status but never store a
            # second copy of the upload or replay it from the task panel.
            saved=json.dumps(data,ensure_ascii=False) if route!='/cloud' else 'null'
            db.execute("INSERT OR REPLACE INTO generation_inputs VALUES(?,?,?)",(key,saved,time.time()))
    token=active.set(job)
    try:
        yield job
    except Exception:
        with transaction() as db:
            db.execute("""UPDATE generation_jobs SET status='failed',expires=0
                WHERE id=? AND generation=? AND status IN ('running','paused','waiting')""",(key,job.generation))
        raise
    finally:
        active.reset(token)


def checkpoint():
    job=active.get()
    if job:
        job.check()
