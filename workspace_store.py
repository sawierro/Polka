"""Optimistic writes for the legacy per-folder JSON document."""
import hashlib
import json
import uuid

import engine
import desk_entities


SEQUENCES=('quotes','cards','turns','searches')


def keyed(entries):
    if not isinstance(entries,list):
        raise ValueError('Ожидался список записей.')
    result={}
    for entry in entries:
        key=entry.get('entryId') if isinstance(entry,dict) else None
        if not isinstance(key,str) or not key or key in result:
            raise ValueError('Отсутствует или повторяется ID записи.')
        result[key]=entry
    return result


def apply_patches(data,request):
    changes=dict(request['changes'])
    patches=request.get('lists',{})
    if not isinstance(patches,dict) or changes.keys() & patches.keys():
        raise ValueError('Неоднозначное изменение списка.')
    for field,patch in patches.items():
        if field not in SEQUENCES or not isinstance(patch,dict):
            raise ValueError('Неизвестный список тетради.')
        by_id=keyed(data.get(field,[]))
        updates=keyed(patch.get('upsert'))
        by_id.update(updates)
        order=patch.get('order',list(by_id))
        if (not isinstance(order,list) or not all(isinstance(k,str) for k in order)
                or len(set(order))!=len(order) or not updates.keys()<=set(order)<=by_id.keys()):
            raise ValueError('Неверный порядок записей тетради.')
        changes[field]=[by_id[key] for key in order]
    return changes


def identify(data):
    for name in SEQUENCES:
        for index, item in enumerate(data.get(name, [])):
            item.setdefault('entryId', str(uuid.uuid5(uuid.NAMESPACE_URL, f'{name}/{index}')))


def verify_translations(previous, quotes):
    """CAS covers the document. Also verify the field the model actually read."""
    old={q['entryId']:q for q in previous}
    for quote in quotes:
        run=quote.get('generatedBy')
        if not run:
            continue
        base=old.get(quote['entryId'])
        if base and base.get('generatedBy')==run and base.get('translation')==quote.get('translation'):
            continue
        if not base or base.get('original')!=quote.get('original'):
            raise ValueError('Цитата удалена или изменена. Повторите перевод.')
        proposal=base.get('proposal') or {}
        if proposal.get('run')==run and proposal.get('text')==quote.get('translation'):
            continue
        if (base.get('translationRun')!=run or quote.get('translationRun')!=run
                or base.get('manual') or quote.get('manual')
                or base.get('edits',{}).get('translation')!=quote.get('edits',{}).get('translation')):
            raise ValueError('Результат перевода устарел. Повторите перевод.')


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
        split=normalized(con)
        if split:
            upgrade_entities(con)
            data=read_fields(con,folder)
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
        changes=apply_patches(data,request)
        if 'quotes' in changes:
            verify_translations(data.get('quotes',[]),changes['quotes'])
        previous={k:data.get(k,[]) for k in changes if k in SEQUENCES}
        data.update(changes)
        identify(data)
        raw = (row[0] if row else "{}") if split else json.dumps(data,ensure_ascii=False)
        if row and split:
            written=con.execute('UPDATE workspace SET revision=revision+1 WHERE folder=? AND revision=?',(folder,expected))
        elif row:
            written = con.execute('UPDATE workspace SET data=?,revision=revision+1 WHERE folder=? AND revision=?',
                                  (raw,folder,expected))
        else:
            written = con.execute('INSERT OR IGNORE INTO workspace(folder,data,revision) VALUES(?,?,1)',(folder,raw))
        if not written.rowcount:
            return current, 409
        if split:
            write_fields(con,folder,changes,revision+1,'user',previous)
        con.execute('INSERT INTO workspace_ops VALUES(?,?,?,?)',(folder,op,fingerprint,revision+1))
        return dict(folder=folder,revision=revision+1), 200


def normalized(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desk_fields'").fetchone() is not None


def write_fields(db,folder,changes,revision,origin,previous=None):
    if desk_entities.enabled(db):
        changes,previous=desk_entities.write(db,folder,changes,previous or {},revision)
    for key,value in changes.items():
        rows=[('',-1,value)]
        if key in SEQUENCES:
            old=keyed((previous or {}).get(key,[]))
            new=keyed(value)
            if not old or list(old)!=list(new):
                db.execute('DELETE FROM desk_fields WHERE folder=? AND field=? AND entry NOT IN (SELECT value FROM json_each(?))',
                           (folder,key,json.dumps(['',*new])))
                # Avoid unique-position collisions while moving surviving rows.
                db.execute('UPDATE desk_fields SET position=-position-2 WHERE folder=? AND field=? AND position>=0',
                           (folder,key))
                db.execute("INSERT OR IGNORE INTO desk_fields(folder,field,entry,position,body,revision,origin) VALUES(?,?,'',-1,'null',?,?)",
                           (folder,key,revision,origin))
                db.executemany('UPDATE desk_fields SET position=? WHERE folder=? AND field=? AND entry=?',
                               [(i,folder,key,k) for i,k in enumerate(new) if k in old])
            rows=[(k,i,item) for i,(k,item) in enumerate(new.items()) if old.get(k)!=item]
        db.executemany("""INSERT INTO desk_fields(folder,field,entry,position,body,revision,origin)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(folder,field,entry) DO UPDATE SET
            position=excluded.position,body=excluded.body,revision=excluded.revision,
            origin=excluded.origin,changed=unixepoch()""",
            [(folder,key,entry,index,json.dumps(item,ensure_ascii=False),revision,origin)
             for entry,index,item in rows])
        if key in ('draft','plan','report'):
            db.execute('''INSERT OR IGNORE INTO document_revisions(folder,field,revision,body,origin)
                VALUES(?,?,?,?,?)''',(folder,key,revision,json.dumps(value,ensure_ascii=False),origin))


def read_fields(db,folder,*,related=True):
    result={}
    for key,pos,body in db.execute('''SELECT field,position,body FROM desk_fields
            WHERE folder=? ORDER BY field,position''',(folder,)):
        if key in ('quotes','turns','cards','searches'):
            if pos==-1:
                result[key]=[]
            else:
                result[key].append(json.loads(body))
        else:
            result[key]=json.loads(body)
    return desk_entities.read(db,folder,result) if related and desk_entities.enabled(db) else result


def upgrade_entities(db):
    if desk_entities.enabled(db):
        return
    desk_entities.create(db)
    for folder,revision in db.execute("SELECT folder,revision FROM workspace").fetchall():
        data=read_fields(db,folder,related=False)
        identify(data)
        fields,_=desk_entities.write(db,folder,{k:v for k,v in data.items() if k in ('quotes','cards','lesson')},
                                     {},revision)
        for key in ('quotes','cards'):
            db.executemany("UPDATE desk_fields SET body=? WHERE folder=? AND field=? AND entry=?",
                           [(json.dumps(entry,ensure_ascii=False),folder,key,entry['entryId'])
                            for entry in fields.get(key,[])])
        if 'lesson' in fields:
            db.execute("UPDATE desk_fields SET body=? WHERE folder=? AND field='lesson'",
                       (json.dumps(fields['lesson'],ensure_ascii=False),folder))
        if read_fields(db,folder)!=data:
            raise ValueError('Не совпадают связанные записи тетради после переноса.')
    db.execute('CREATE TABLE IF NOT EXISTS desk_migrations(version INTEGER, applied INTEGER DEFAULT (unixepoch()))')
    db.execute('INSERT INTO desk_migrations(version) VALUES(3)')


def history(request):
    folder,quote=request.get('folder'),request.get('quote')
    if not isinstance(folder,str) or not isinstance(quote,str):
        raise ValueError('Выберите цитату.')
    with engine.database() as db:
        if not desk_entities.enabled(db):
            return {'versions':[]}
        rows=db.execute("""SELECT revision,body FROM desk_translation_history
            WHERE folder=? AND quote=? ORDER BY revision DESC LIMIT 50""",(folder,quote))
        return {'versions':[dict(revision=rev,**json.loads(body)) for rev,body in rows]}


def convert(db,rollback):
    if normalized(db)!=rollback:
        return
    if not rollback:
        db.execute('''CREATE TABLE desk_fields(
            folder TEXT REFERENCES workspace(folder),field TEXT,entry TEXT,position INTEGER,
            body TEXT,revision INTEGER,origin TEXT,changed INTEGER DEFAULT (unixepoch()),
            PRIMARY KEY(folder,field,entry),UNIQUE(folder,field,position))''')
        db.execute('''CREATE TABLE IF NOT EXISTS document_revisions(
            folder TEXT REFERENCES workspace(folder),field TEXT,revision INTEGER,
            body TEXT,origin TEXT,changed INTEGER DEFAULT (unixepoch()),PRIMARY KEY(folder,field,revision))''')
        desk_entities.create(db)
    for folder,raw,revision in db.execute('SELECT folder,data,revision FROM workspace').fetchall():
        if rollback:
            data=read_fields(db,folder)
            db.execute('UPDATE workspace SET data=? WHERE folder=?',(json.dumps(data,ensure_ascii=False),folder))
        else:
            data=json.loads(raw)
            identify(data)
            write_fields(db,folder,data,revision,'import')
            if read_fields(db,folder)!=data:
                raise ValueError('Не совпадают поля тетради после переноса.')
    if rollback:
        if desk_entities.enabled(db):
            for table in ('desk_translations','desk_attempts','desk_lessons'):
                db.execute('DROP TABLE '+table)
        db.execute('DROP TABLE desk_fields')
    db.execute('CREATE TABLE IF NOT EXISTS desk_migrations(version INTEGER, applied INTEGER DEFAULT (unixepoch()))')
    db.execute('INSERT INTO desk_migrations(version) VALUES(?)',(1 if rollback else 3,))
    if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Не пройдена проверка целостности.')


def migrate(rollback=False):
    """Run offline with the HTTP server stopped. Keep both backup and trial."""
    import shutil
    import sqlite3
    from contextlib import closing
    workspace({'folder':''})
    with engine.database() as db:
        db.execute('BEGIN IMMEDIATE')
        if normalized(db)!=rollback:
            return None
        backup=engine.STATE/'backups'/uuid.uuid4().hex
        backup.mkdir(parents=True)
        for path in engine.STATE.glob('*.json'):
            shutil.copy2(path,backup/path.name)
        with engine.database() as reader,closing(sqlite3.connect(backup/'shelf.db')) as copy:
            reader.backup(copy)
            with closing(sqlite3.connect(backup/'trial.db')) as trial:
                copy.backup(trial)
                trial.execute('PRAGMA foreign_keys=ON')
                with trial:
                    trial.execute('BEGIN IMMEDIATE')
                    convert(trial,rollback)
        convert(db,rollback)
    return backup


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--rollback',action='store_true')
    args=parser.parse_args()
    print(migrate(args.rollback) or 'Версия не изменилась.')
