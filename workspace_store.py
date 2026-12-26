"""Optimistic writes for the legacy per-folder JSON document."""
import hashlib
import json
import uuid

import engine


def identify(data):
    for name in ('quotes', 'cards', 'turns', 'searches'):
        for index, item in enumerate(data.get(name, [])):
            item.setdefault('entryId', str(uuid.uuid5(uuid.NAMESPACE_URL, f'{name}/{index}')))


def workspace(request):
    folder = request['folder']
    if not isinstance(folder, str):
        raise ValueError('Не выбрана папка')
    with engine.database() as con:
        con.execute('BEGIN IMMEDIATE')
        con.execute('CREATE TABLE IF NOT EXISTS workspace(folder TEXT PRIMARY KEY, data TEXT)')
        if 'revision' not in {r[1] for r in con.execute('PRAGMA table_info(workspace)')}:
            con.execute('ALTER TABLE workspace ADD COLUMN revision INTEGER NOT NULL DEFAULT 0')
        con.execute('''CREATE TABLE IF NOT EXISTS workspace_ops(
            folder TEXT, operation TEXT, fingerprint TEXT, revision INTEGER,
            PRIMARY KEY(folder, operation))''')
        row = con.execute('SELECT data,revision FROM workspace WHERE folder=?',(folder,)).fetchone()
        data, revision = (json.loads(row[0]),row[1]) if row else ({},0)
        identify(data)
        current = dict(folder=folder, revision=revision, data=data)
        if set(request) == {'folder'}:
            return current, 200
        expected, op, changes = map(request.get, ('expected_revision','operation','changes'))
        if ('data' in request or type(expected) is not int or not isinstance(changes,dict)
                or not isinstance(op,str) or not 1 <= len(op) <= 128):
            raise ValueError('Скопируйте несохранённый текст и обновите вкладку.')
        fingerprint = hashlib.sha256(json.dumps(request,sort_keys=True).encode()).hexdigest()
        previous = con.execute('SELECT fingerprint, revision FROM workspace_ops WHERE folder=? AND operation=?',
                               (folder,op)).fetchone()
        if previous:
            if previous[0] != fingerprint:
                raise ValueError('Изменилось содержание операции')
            return dict(folder=folder,revision=previous[1]), 200
        if expected != revision:
            return dict(current,error='Тетрадь изменилась'), 409
        data.update(changes)
        identify(data)
        raw = json.dumps(data,ensure_ascii=False)
        if row:
            written = con.execute('UPDATE workspace SET data=?,revision=revision+1 WHERE folder=? AND revision=?',
                                  (raw,folder,expected))
        else:
            written = con.execute('INSERT OR IGNORE INTO workspace(folder,data,revision) VALUES(?,?,1)',(folder,raw))
        if not written.rowcount:
            return current, 409
        con.execute('INSERT INTO workspace_ops VALUES(?,?,?,?)',(folder,op,fingerprint,revision+1))
        return dict(folder=folder,revision=revision+1), 200
