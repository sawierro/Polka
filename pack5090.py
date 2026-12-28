"""Build an offline Windows worker for indexed passages using an existing Qwen model."""
import hashlib
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

import semantic

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
MANIFEST = Path('models/manifests/registry.ollama.ai/library') / semantic.NAME.replace(':', '/')
ARCHIVE = DATA / 'Polka5090.zip'


def snapshot(target):
    source = DATA / 'shelf.sqlite3'
    if not source.is_file():
        raise FileNotFoundError(source)
    with sqlite3.connect(target) as db:
        db.execute('ATTACH DATABASE ? AS shelf', (str(source),))
        db.execute('CREATE TABLE chunks(id INTEGER PRIMARY KEY, body TEXT NOT NULL, vec BLOB)')
        db.execute('INSERT INTO chunks(id,body) SELECT id,body FROM shelf.chunks')
        count = db.execute('SELECT count(*) FROM chunks').fetchone()[0]
        if not count:
            raise ValueError('Сначала проиндексируйте книги.')
        print(f'Фрагментов: {count}', flush=True)


def pack():
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError('Python 3.12 required')
    import numpy
    runtime = DATA / 'python5090.zip'
    if not runtime.exists():
        subprocess.run(['curl.exe', '-fLSs', 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip',
                        '-o', str(runtime.with_suffix('.tmp'))], check=True)
        runtime.with_suffix('.tmp').replace(runtime)
    manifest = (ROOT / MANIFEST).read_bytes()
    with tempfile.TemporaryDirectory(dir=DATA) as folder:
        work = Path(folder)
        snapshot(work / 'job.db')
        with zipfile.ZipFile(work / ARCHIVE.name, 'w', allowZip64=True) as archive:
            archive.write(work / 'job.db', 'job.db')
            archive.writestr('digest.txt', hashlib.sha256(manifest).hexdigest())
            with zipfile.ZipFile(runtime) as python:
                for name in python.namelist():
                    content = python.read(name)
                    if name == 'python312._pth':
                        content += b'\r\n..\r\n'
                    archive.writestr('runtime/' + name, content)
            site = Path(numpy.__file__).parent.parent
            for directory in (site/'numpy', site/'numpy.libs', ROOT/'models/ollama/lib'):
                for path in directory.rglob('*'):
                    if path.is_file() and path.suffix in ('.py', '.dll', '.pyd', '.txt'):
                        archive.write(path, path.relative_to(site if site in path.parents else ROOT))
            for name in ('Run5090.cmd', 'transfer5090.py', 'semantic.py', 'editions.py',
                         'models/ollama/ollama.exe'):
                archive.write(ROOT/name, name)
        (work / ARCHIVE.name).replace(ARCHIVE)
    print(ARCHIVE)


if __name__ == '__main__':
    pack()
