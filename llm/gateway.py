"""One request budget and a bounded, content-free local event log."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import json
import secrets
from threading import Lock
from time import monotonic


@dataclass
class Operation:
    max_calls: int = 64
    deadline: float = field(default_factory=lambda:monotonic()+1800)
    id: str = field(default_factory=lambda:secrets.token_hex(12))
    calls: int = 0
    remaining: int = 512000
    output: int = 64000
    lock: Lock = field(default_factory=Lock)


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


def sent():
    if attempt.get() is not None:
        attempt.get()["delivery"]="UNKNOWN"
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
            raise ValueError("Исчерпан лимит операции. Уменьшите объём материалов.")
        log("START")
        try:
            result=adapter(min(timeout,remaining))
        except Exception as exc:
            state["duration"]=monotonic()-start
            log("TIMEOUT" if isinstance(exc,TimeoutError) else "INVALID")
            raise
        state.update(delivery="CONFIRMED",duration=monotonic()-start)
        if monotonic()>op.deadline:
            log("TIMEOUT")
            raise ValueError("Истекло время операции.")
        log("SUCCESS")
        return result
    finally:
        attempt.reset(token)
