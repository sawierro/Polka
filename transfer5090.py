"""Run an isolated GPU job and atomically import its verified vectors."""
import json
import hashlib
import os
import http.client
from pathlib import Path
import shutil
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


BF16_MAGIC = b'Polka5090-bf16-v2'
F16_MAGIC = b'Polka5090-fp16-v2'
FORMATS = {'BF16': (semantic.BF16_PREFIX, BF16_MAGIC), 'F16': (semantic.F16_PREFIX, F16_MAGIC)}
PAIRED_MAGIC = (BF16_MAGIC, F16_MAGIC)


def paired_header(source_digest, prefix, magic):
    contract = semantic.encoding_contract(prefix + source_digest.hex())
    return magic + source_digest + hashlib.sha256(contract.encode()).digest()


def header(model):
    for prefix, magic in FORMATS.values():
        if model.startswith(prefix):
            digest = bytes.fromhex(model[len(prefix):].split('|')[0])
            return paired_header(digest, prefix, magic)
    return MAGIC + hashlib.sha256(model.encode()).digest()


def document_profile(model, request):
    """Allow cross-precision retrieval only for the same Qwen3 Embedding 8B architecture."""
    name = model.rsplit(':', 1)[0]
    tags = request('tags')['models']
    for precision, (prefix, _) in FORMATS.items():
        if semantic.version(tags, name=name, quantization=precision) == model:
            break
    else:
        return model
    info = request('show', {'model': name}).get('model_info', {})
    if (info.get('general.basename') != 'Qwen3-Embedding'
            or info.get('qwen3.embedding_length') != semantic.DIMENSION
            or info.get('qwen3.block_count') != 36):
        return model
    return prefix + hashlib.sha256(model.encode()).hexdigest()


def paired_profile(path, tags):
    with path.open('rb') as stream:
        magic = stream.read(len(BF16_MAGIC))
        for prefix, marker in FORMATS.values():
            if marker == magic:
                break
        else:
            return None
        digest = stream.read(32)
        if len(digest) != 32 or stream.read(32) != paired_header(digest, prefix, magic)[-32:]:
            raise ValueError('Повреждён заголовок или изменился формат эмбеддингов.')
    local = semantic.version(tags)
    if not local:
        raise ValueError('Для запросов нужна локальная ' + semantic.NAME)
    return prefix + digest.hex() + '|' + local


def source(key, body):
    return KEY.pack(key) + hashlib.sha256(body.encode()).digest()


def export(db, model, target):
    temporary = target.with_suffix('.part')
    checksum = hashlib.sha256()
    with temporary.open('wb') as out:
        signature = header(model)
        out.write(signature)
        if signature.startswith(PAIRED_MAGIC):
            checksum.update(signature)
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
        signature = header(model)
        if signature.startswith(PAIRED_MAGIC):
            checksum.update(signature)
        if stream.read(len(signature)) != signature:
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
        db.execute('CREATE TABLE IF NOT EXISTS imported_encoder(id INTEGER PRIMARY KEY, version TEXT)')
        db.execute('INSERT OR REPLACE INTO imported_encoder VALUES(1,?)', (model,))
        editions.publish(db, model, semantic.DIMENSION)
        return count


def supplied_model():
    files = sorted((ROOT/'MODEL').rglob('*.gguf'))
    if len(files) > 1:
        raise ValueError('Оставьте в MODEL один GGUF модели эмбеддингов.')
    return files[0] if files else None


def register_gguf(request, file, store, *, permanent=False):
    print('Проверяю GGUF / Checking GGUF:', file.name, flush=True)
    with file.open('rb') as stream:
        if stream.read(4) != b'GGUF':
            raise ValueError('Файл не в формате GGUF.')
        stream.seek(0)
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    name = 'polka-embedding:' + digest[:24]
    blob = store/'blobs'/('sha256-' + digest)
    blob.parent.mkdir(parents=True, exist_ok=True)
    if not blob.exists():
        if not permanent:
            try:
                blob.hardlink_to(file)
            except OSError:
                pass
        if not blob.exists():
            temporary = blob.with_suffix('.part')
            shutil.copyfile(file, temporary)
            temporary.replace(blob)
    if not any(item['name'] == name for item in request('tags')['models']):
        request('create', {'model': name, 'files': {'model.gguf': 'sha256:' + digest}, 'stream': False})
    return name


def find_models():
    inbox = ROOT/'MODEL'
    if supplied_model():
        return ROOT/'worker-models'
    if inbox.exists():
        for manifests in inbox.rglob('manifests'):
            if (manifests.parent/'blobs').is_dir():
                return manifests.parent.resolve()

    roots = [ROOT/'models', ROOT.parent/'models', Path.home()/'.ollama/models']
    if os.getenv('OLLAMA_MODELS'):
        roots.insert(0, Path(os.environ['OLLAMA_MODELS']))
    available = [folder for folder in roots if (folder/'manifests').is_dir() and (folder/'blobs').is_dir()]
    for folder in available:
        if any('embed' in str(path.relative_to(folder)).lower()
               for path in (folder/'manifests').rglob('*') if path.is_file()):
            return folder.resolve()
    if available:
        return available[0].resolve()
    raise ValueError('Укажите в OLLAMA_MODELS папку с manifests и blobs.')


def select_model(request, selected=None):
    tags = request('tags')['models']
    choices = {}
    for item in tags:
        name = item.get('name')
        if selected and name != selected:
            continue
        if not name or not semantic.version(tags, name=name, quantization=None):
            continue
        info = request('show', {'model': name})
        capabilities = info.get('capabilities')
        if capabilities and 'embedding' not in capabilities:
            continue
        if not capabilities and 'embed' not in name.lower():
            continue
        sizes = [v for k, v in info.get('model_info', {}).items() if k.endswith('.embedding_length')]
        if sizes and semantic.DIMENSION not in sizes:
            continue
        choices[name] = item['details'].get('quantization_level', '')
    if not choices:
        raise ValueError(f'Нет локальной модели эмбеддингов Ollama на {semantic.DIMENSION} чисел.')
    preferred = [name for name, fmt in choices.items() if fmt.upper() in FORMATS]
    if len(preferred) == 1:
        name = preferred[0]
    elif len(choices) == 1:
        name = next(iter(choices))
    else:
        for index, (tag, fmt) in enumerate(choices.items(), 1):
            print(index, tag, fmt)
        number = int(input('Выберите номер модели / Select model: '))
        if not 1 <= number <= len(choices):
            raise ValueError('Неверный номер модели.')
        name = list(choices)[number-1]
    print(name, choices[name], flush=True)
    return semantic.version(tags, name=name, quantization=None)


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

    store = find_models()
    store.mkdir(exist_ok=True)
    env = dict(os.environ, OLLAMA_HOST=host, OLLAMA_MODELS=str(store), OLLAMA_NOPRUNE='1',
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
                file = supplied_model()
                selected = register_gguf(request, file, store) if file else None
                yield request, selected
                return
            raise RuntimeError('Проверьте worker.log и папку models.')
        finally:
            proc.terminate()
            proc.wait()


def gpu_check(request, name):
    for item in request('ps')['models']:
        if item['name'] == name and item['size_vram'] == item['size'] > 0:
            return
    raise RuntimeError('Модель не загружена полностью на GPU. См. worker.log.')


def encode_batch(batch, name, request):
    """Retry numerical errors only. Keep the original fragment boundaries and order."""
    texts = [body for _, body in batch]

    def attempt(size=None):
        def transport(endpoint, payload):
            payload['options']['num_batch'] = size
            return request(endpoint, payload)

        try:
            return semantic.encode(texts, name=name, transport=request if size is None else transport)
        except RuntimeError as error:
            if 'unsupported value: NaN' not in str(error):
                raise
            raise semantic.InvalidEmbedding(str(error)) from error

    try:
        return attempt()
    except semantic.InvalidEmbedding as error:
        if len(batch) > 1:
            middle = len(batch) // 2
            print(f'NaN: проверяю фрагменты {batch[0][0]}–{batch[-1][0]} меньшими группами.', flush=True)
            return np.concatenate([encode_batch(part, name, request)
                                   for part in (batch[:middle], batch[middle:])])
        key = batch[0][0]
        print(f'NaN: повторяю фрагмент {key} отдельно с меньшим num_batch.', flush=True)
        for size in (128, 32):
            try:
                return attempt(size)
            except semantic.InvalidEmbedding:
                continue
        raise ValueError(f'NaN у фрагмента {key}. Прогресс сохранён в job.db. См. worker.log.') from error


def calculate(db, model, request):
    name = model.rsplit(':', 1)[0]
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
        vectors = encode_batch(batch, name, request)
        completed = done + len(batch)
        if done == initial or completed == total or time.monotonic() - report >= 10:
            gpu_check(request, name)
            if semantic.version(request('tags')['models'], name=name, quantization=None) != model:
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
        with server() as (request, selected):
            model = select_model(request, selected)
            profile = document_profile(model, request)
            precision = 'F16' if profile.startswith(semantic.F16_PREFIX) else 'BF16'
            print(f'Документы {precision} / запросы Q4' if profile.startswith(semantic.REMOTE_PREFIXES)
                  else 'Для запросов потребуется та же модель.', flush=True)
            calculate(db, model, request)
        export(db, profile, ROOT/RESULT)
    print('Готово. Верните файл', ROOT/RESULT)


def install():
    import engine
    import local_server
    if not engine.DB.is_file():
        raise FileNotFoundError(engine.DB)
    local_server.start()
    model = paired_profile(ROOT/RESULT, engine.local_models())
    if model:
        precision = 'F16' if model.startswith(semantic.F16_PREFIX) else 'BF16'
        print(f'Документы {precision} / запросы ' + semantic.NAME)
    else:
        file = supplied_model()
        if file:
            register_gguf(lambda endpoint, body=None: engine.ollama(endpoint, body, timeout=600),
                          file, ROOT/'models', permanent=True)
        tags = engine.local_models()
        with (ROOT/RESULT).open('rb') as stream:
            signature = stream.read(len(header('')))
        for item in tags:
            model = semantic.version(tags, name=item.get('name'), quantization=None)
            if model and header(model) == signature:
                break
        else:
            raise ValueError('Установите ту же модель Ollama, которой рассчитаны векторы. Проверьте файл результата.')
    with engine.database() as db:
        count = restore(db, model, ROOT/RESULT)
    print(f'Готово. Импортировано векторов: {count}')


if __name__ == '__main__':
    run() if sys.argv[1:] == ['run'] else install()
