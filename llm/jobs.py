"""Durable operation IDs. Database transactions never span a model request."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import time

import engine

active = ContextVar('job', default=None)
LEASE = 1900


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
        yield db


def control(key,action):
    if not isinstance(key,str) or not 1<=len(key)<=128:
        raise ValueError('Не задан идентификатор задания')
    with transaction() as db:
        if action=='cancel':
            db.execute("INSERT OR IGNORE INTO generation_jobs(id,status) VALUES(?,'cancelled')",(key,))
            db.execute("UPDATE generation_jobs SET status='cancelled' WHERE id=? AND status IN ('paused','running')",(key,))
        elif action in ('pause','resume'):
            before,after=('running','paused') if action=='pause' else ('paused','running')
            db.execute('UPDATE generation_jobs SET status=? WHERE id=? AND status=?',(after,key,before))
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
            if not row or row[1]<time.time() or row[0] not in ('running','paused'):
                raise Stopped()
            if row[0]=='running':
                return
            time.sleep(.25)

    def update(self,fields,params):
        with transaction() as db:
            changed=db.execute(f"""UPDATE generation_jobs SET {fields} WHERE id=? AND generation=?
                AND status='running' AND expires>=?""",(*params,self.key,self.generation,time.time()))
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
                generation=? AND status='running' AND expires>=?""",(self.key,self.generation,time.time()))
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
    digest=hashlib.sha256(json.dumps([route,data],sort_keys=True).encode()).hexdigest()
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
    token=active.set(job)
    try:
        yield job
    except Exception:
        with transaction() as db:
            db.execute("""UPDATE generation_jobs SET status='failed',expires=0
                WHERE id=? AND generation=? AND status IN ('running','paused')""",(key,job.generation))
        raise
    finally:
        active.reset(token)


def checkpoint():
    job=active.get()
    if job:
        job.check()
