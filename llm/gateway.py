"""One request budget and a bounded, content-free local event log."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import json
from .contracts import Failure, Status
import hashlib
import secrets
from threading import Lock
from time import monotonic, time


@dataclass
class Operation:
    max_calls: int = 64
    deadline: float = field(default_factory=lambda:monotonic()+1800)
    id: str = field(default_factory=lambda:secrets.token_hex(12))
    calls: int = 0
    remaining: int = 512000
    output: int = 64000
    lock: Lock = field(default_factory=Lock)


budget_id = ContextVar("budget_id",default=None)


@contextmanager
def shared_budget(key):
    if key is not None and (not isinstance(key,str) or not 1<=len(key)<=128):
        raise ValueError("Неверный ID общего бюджета.")
    token=budget_id.set(key)
    try:
        yield
    finally:
        budget_id.reset(token)


current = ContextVar("operation",default=None)
attempt = ContextVar("attempt",default=None)
events = deque(maxlen=1500)
event_lock = Lock()


@contextmanager
def operation(**limits):
    op = Operation(**limits)
    token = current.set(op)
    try:
        yield op
    finally:
        current.reset(token)


def diagnostics(operation_id=None):
    with event_lock:
        return [dict(e) for e in events if (not operation_id or e['operation']==operation_id)
                and monotonic()-e['time']<86400]


def log(status):
    state = attempt.get()
    with event_lock:
        events.append(dict(state,status=status,time=monotonic()))


local_slot=Lock()


def update_budget(db, size=0, output=0, *, send=False):
    key=budget_id.get()
    if key is None:
        return float('inf')
    db.execute("""CREATE TABLE IF NOT EXISTS generation_budgets(
        id TEXT PRIMARY KEY, expires REAL, calls INTEGER, input INTEGER, output INTEGER)""")
    db.execute("INSERT OR IGNORE INTO generation_budgets VALUES(?,?,0,0,0)",(key,time()+1800))
    expires,calls,consumed,reserved=db.execute(
        "SELECT expires,calls,input,output FROM generation_budgets WHERE id=?",(key,)).fetchone()
    remaining=expires-time()
    if send:
        if remaining<=0 or calls>=64 or consumed+size>512000 or reserved+output>64000:
            raise Failure(Status.LIMIT,"Исчерпан общий бюджет операции.")
        db.execute("UPDATE generation_budgets SET calls=calls+1,input=input+?,output=output+? WHERE id=?",
                   (size,output,key))
    return remaining


def budget_time():
    if budget_id.get() is None:
        return float('inf')
    from . import jobs
    with jobs.transaction() as db:
        return update_budget(db)


def continue_budget():
    """An explicit resume after an interruption opens a time window with the same quota."""
    budget_time()
    from . import jobs
    with jobs.transaction() as db:
        now=time()
        db.execute("UPDATE generation_budgets SET expires=? WHERE id=? AND expires<=?",
                   (now+1800,budget_id.get(),now))


def sent():
    from . import jobs
    state=attempt.get()
    job=jobs.active.get()
    if job or (state is not None and budget_id.get() is not None):
        while True:
            jobs.checkpoint()
            with jobs.transaction() as db:
                if job:
                    changed=db.execute("""UPDATE generation_jobs SET delivery='UNKNOWN',calls=calls+1
                        WHERE id=? AND generation=? AND status='running' AND expires>=?""",
                        (job.key,job.generation,time()))
                    if not changed.rowcount:
                        continue
                if state is not None:
                    update_budget(db,state["input_bound"],state["output_bound"] or 0,send=True)
                break
    if state is not None:
        state["delivery"]="UNKNOWN"
        log("SENT")


def reserve_local(request):
    options=request["options"]
    # One token per UTF-8 byte is deliberately conservative for byte-level BPE.
    size=len(json.dumps(request,ensure_ascii=False).encode())+128
    output=options["num_predict"]
    if size+output>options["num_ctx"]:
        raise ValueError("Недостаточно места в контексте. Сократите текст или историю.")
    return size,output


def call(provider,prompt,timeout,adapter,*,output=None):
    from . import jobs
    jobs.checkpoint()
    op=current.get() or Operation()
    if provider=="ollama":
        size,output=reserve_local(prompt)
    else:
        size=len(prompt.encode())
    with op.lock:
        remaining=op.deadline-monotonic()
        allowed=remaining>0 and op.calls<op.max_calls and size<=op.remaining and (output or 0)<=op.output
        if allowed:
            op.calls+=1
            op.remaining-=size
            op.output-=output or 0
        number=op.calls
    state=dict(operation=op.id,attempt=number,provider=provider,adapter=1,delivery="NOT_SENT",
               input_bound=size,output_bound=output,cost=None)
    token=attempt.set(state)
    start=monotonic()
    try:
        if not allowed:
            log("LIMIT")
            raise Failure(Status.LIMIT,"Исчерпан лимит операции. Уменьшите объём материалов.")
        log("START")
        job=jobs.active.get()
        version=hashlib.sha256(json.dumps([1,provider,prompt],sort_keys=True).encode()).hexdigest()
        if job and provider!="ollama":
            cached=job.prior(number,version)
            if cached is not None:
                log("RESTORED")
                return cached
        try:
            if provider=="ollama":
                if not local_slot.acquire(timeout=min(timeout,remaining)):
                    raise TimeoutError()
                try:
                    jobs.checkpoint()
                    remaining=op.deadline-monotonic()
                    available=budget_time()
                    if available>0:
                        remaining=min(remaining,available)
                    if remaining<=0:raise TimeoutError()
                    result=adapter(min(timeout,remaining))
                finally:
                    local_slot.release()
            else:
                result=adapter(min(timeout,remaining,max(.01,budget_time())))
            if job and provider!="ollama":
                job.record(number,version,result)
            jobs.checkpoint()
        except Exception as exc:
            state["duration"]=monotonic()-start
            status=Status.INVALID
            if isinstance(exc,Failure):status=exc.status
            elif isinstance(exc,TimeoutError):status=Status.TIMEOUT
            elif isinstance(exc,jobs.Stopped):status=Status.CANCELLED
            log(status)
            raise
        state.update(delivery="CONFIRMED",duration=monotonic()-start)
        if monotonic()>op.deadline:
            log("TIMEOUT")
            raise ValueError("Истекло время операции.")
        log("SUCCESS")
        return result
    finally:
        attempt.reset(token)
