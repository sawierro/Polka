"""Run an isolated GPU job and atomically import its verified vectors."""
import json
import hashlib
import os
import http.client
from pathlib import Path
import socket
import sqlite3
import struct
import subprocess
import sys
import time
from contextlib import contextmanager, closing

import numpy as np
import semantic
import editions

ROOT = Path(__file__).resolve().parent
RESULT = 'Polka-vectors.bin'
KEY = struct.Struct('<q')
MAGIC = b'Polka5090-v1'


def header(model):
    return MAGIC + hashlib.sha256(model.encode()).digest()


def source(key, body):
    return KEY.pack(key) + hashlib.sha256(body.encode()).digest()


def export(db, model, target):
    temporary = target.with_suffix('.part')
    checksum = hashlib.sha256()
    with temporary.open('wb') as out:
        out.write(header(model))
        for key, body, vector in db.execute('SELECT id,body,vec FROM chunks ORDER BY id'):
            if not vector or len(vector) != semantic.BYTES:
                raise ValueError(f'Нет вектора {key}')
            record = source(key, body) + vector
            checksum.update(record)
            out.write(record)
        out.write(checksum.digest())
    temporary.replace(target)


def restore(db, model, path):
    checksum = hashlib.sha256()
    with path.open('rb') as stream:
        if stream.read(len(header(model))) != header(model):
            raise ValueError('Версия модели или формат файла не совпадает.')
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM vec')
        count = 0
        for key, body in db.execute('SELECT id,body FROM chunks ORDER BY id'):
            expected = source(key, body)
            if stream.read(len(expected)) != expected:
                raise ValueError(f'Тексты изменились или файл повреждён у фрагмента {key}.')
            vector = stream.read(semantic.BYTES)
            if len(vector) != semantic.BYTES or not np.isclose(
                    np.linalg.norm(np.frombuffer(vector, dtype='<f4')), 1, atol=1e-4):
                raise ValueError(f'Повреждён вектор {key}')
            checksum.update(expected)
            checksum.update(vector)
            db.execute('INSERT INTO vec(id,model,vec) VALUES(?,?,?)', (key, model, vector))
            count += 1
        if not count or stream.read(33) != checksum.digest():
            raise ValueError('Неверная сумма или число фрагментов.')
        db.execute('DELETE FROM vec_stage')
        editions.publish(db, model, semantic.DIMENSION)
        return count


def find_models():
    manifest = Path('manifests/registry.ollama.ai/library') / semantic.NAME.replace(':', '/')
    roots = [ROOT/'models', ROOT.parent/'models', Path.home()/'.ollama/models']
    if os.getenv('OLLAMA_MODELS'):
        roots.insert(0, Path(os.environ['OLLAMA_MODELS']))
    expected = (ROOT/'digest.txt').read_text().strip()
    for folder in roots:
        path = folder / manifest
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            continue
        model = json.loads(path.read_bytes())
        for part in [model['config'], *model['layers']]:
            blob = folder/'blobs'/part['digest'].replace(':', '-')
            if not blob.is_file() or blob.stat().st_size != part['size']:
                break
            with blob.open('rb') as stream:
                if 'sha256:' + hashlib.file_digest(stream, 'sha256').hexdigest() != part['digest']:
                    break
        else:
            return folder.resolve()
    raise ValueError(f'Нужна {semantic.NAME}. Укажите в OLLAMA_MODELS папку с manifests и blobs.')


@contextmanager
def server():
    listing = subprocess.check_output(['nvidia-smi', '--query-gpu=name,uuid', '--format=csv,noheader'],
                                      text=True)
    device = next((line.split(',')[1].strip() for line in listing.splitlines() if 'RTX 5090' in line), None)
    if not device:
        raise RuntimeError('RTX 5090 не обнаружена. Проверьте драйвер NVIDIA.')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        host = f'127.0.0.1:{sock.getsockname()[1]}'
    def request(endpoint, body=None):
        with closing(http.client.HTTPConnection(host, timeout=600)) as client:
            client.request('GET' if body is None else 'POST', '/api/' + endpoint,
                           None if body is None else json.dumps(body), {'Content-Type': 'application/json'})
            response = client.getresponse()
            data = json.load(response)
            if response.status != 200:
                raise RuntimeError(data.get('error', response.status))
            return data

    env = dict(os.environ, OLLAMA_HOST=host, OLLAMA_MODELS=str(find_models()), OLLAMA_NOPRUNE='1',
               CUDA_VISIBLE_DEVICES=device, OLLAMA_NO_CLOUD='1', OLLAMA_NUM_PARALLEL='1')
    with (ROOT/'worker.log').open('ab') as log:
        proc = subprocess.Popen([str(ROOT/'models/ollama/ollama.exe'), 'serve'], env=env,
                                stdout=log, stderr=log)
        try:
            for _ in range(120):
                if proc.poll() is not None:
                    break
                try:
                    request('version')
                except OSError:
                    time.sleep(.25)
                    continue
                yield request
                return
            raise RuntimeError('Проверьте worker.log и папку models.')
        finally:
            proc.terminate()
            proc.wait()


def gpu_check(request):
    for item in request('ps')['models']:
        if item['name'] == semantic.NAME and item['size_vram'] == item['size'] > 0:
            return
    raise RuntimeError('Модель не загружена полностью на GPU. См. worker.log.')


def calculate(db, model, request):
    db.execute('CREATE TABLE IF NOT EXISTS profile(model TEXT)')
    if not db.execute('SELECT 1 FROM profile WHERE model=?', (model,)).fetchone():
        db.execute('UPDATE chunks SET vec=NULL')
        db.execute('DELETE FROM profile')
        db.execute('INSERT INTO profile VALUES(?)', (model,))
        db.commit()
    total, done = db.execute('SELECT count(*),count(vec) FROM chunks').fetchone()
    print(f'{model} | {done}/{total}', flush=True)
    start = time.monotonic()
    initial = done
    report = start
    last = 0
    while done < total:
        batch = db.execute('SELECT id,body FROM chunks WHERE id>? AND vec IS NULL ORDER BY id LIMIT ?',
                           (last, semantic.BATCH)).fetchall()
        vectors = semantic.encode([body for _, body in batch], transport=request)
        completed = done + len(batch)
        if done == initial or completed == total or time.monotonic() - report >= 10:
            gpu_check(request)
            if semantic.version(request('tags')['models']) != model:
                raise ValueError('Модель изменилась.')
            report = time.monotonic()
            rate = (completed-initial) / max(report-start, .001)
            print(f'RTX 5090 | {completed}/{total} | {rate:.2f} фр./с', flush=True)
        with db:
            db.executemany('UPDATE chunks SET vec=? WHERE id=?',
                           [(v.tobytes(), row[0]) for row, v in zip(batch, vectors)])
        last = batch[-1][0]
        done = completed
    print(f'{done}/{total}. Сохраняю результат…', flush=True)


def run():
    job = ROOT/'job.db'
    if not job.is_file():
        raise FileNotFoundError(job)
    import ctypes
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    with closing(sqlite3.connect(job)) as db:
        with server() as request:
            models = request('tags')['models']
            model = semantic.version(models)
            if not model or (ROOT/'digest.txt').read_text() not in [
                    m['digest'] for m in models if m['name'] == semantic.NAME]:
                raise ValueError('Проверьте локальную модель Ollama.')
            calculate(db, model, request)
        export(db, model, ROOT/RESULT)
    print('Готово. Верните файл', ROOT/RESULT)


def install():
    import engine
    import local_server
    if not engine.DB.is_file():
        raise FileNotFoundError(engine.DB)
    local_server.start()
    model = engine.embedding_version()
    if not model:
        raise ValueError('Нет локальной модели ' + semantic.NAME)
    with engine.database() as db:
        count = restore(db, model, ROOT/RESULT)
    print(f'Готово. Импортировано векторов: {count}')


if __name__ == '__main__':
    run() if sys.argv[1:] == ['run'] else install()
