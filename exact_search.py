"""Exact query processing and immutable local vector files."""
import hashlib
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid
import numpy as np


SCHEMA = """
CREATE TABLE IF NOT EXISTS search_epoch(id INTEGER PRIMARY KEY CHECK(id=1),version INTEGER NOT NULL);
INSERT OR IGNORE INTO search_epoch VALUES(1,0);
CREATE TABLE IF NOT EXISTS search_snapshot(
 name TEXT PRIMARY KEY,epoch INTEGER,profile TEXT,manifest_hash TEXT,state TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_ready_snapshot ON search_snapshot(state) WHERE state='ready';
CREATE VIRTUAL TABLE IF NOT EXISTS unicode_words USING fts5(title,loc,body,tokenize='unicode61');
CREATE TRIGGER IF NOT EXISTS source_insert AFTER INSERT ON chunks BEGIN
 INSERT INTO unicode_words(rowid,title,loc,body) SELECT new.id,path,new.loc,new.body FROM books WHERE id=new.book;
 UPDATE search_epoch SET version=version+1;
END;
CREATE TRIGGER IF NOT EXISTS source_delete AFTER DELETE ON chunks BEGIN
 DELETE FROM unicode_words WHERE rowid=old.id;
 UPDATE search_epoch SET version=version+1;
END;
CREATE TRIGGER IF NOT EXISTS source_edit AFTER UPDATE OF body,loc,book ON chunks BEGIN
 UPDATE unicode_words SET body=new.body,loc=new.loc,title=(SELECT path FROM books WHERE id=new.book) WHERE rowid=new.id;
 UPDATE search_epoch SET version=version+1;
END;
CREATE TRIGGER IF NOT EXISTS source_move AFTER UPDATE OF path ON books BEGIN
 UPDATE unicode_words SET title=new.path WHERE rowid IN (SELECT id FROM chunks WHERE book=new.id);
 UPDATE search_epoch SET version=version+1;
END;
"""


def bind_vectors(db):
    # The embedded index is atomically swapped with the staging table by engine.embed.
    for event in ('INSERT','DELETE','UPDATE'):
        db.execute(f'CREATE TRIGGER IF NOT EXISTS exact_vec_{event} AFTER {event} ON vec BEGIN '
                   'UPDATE search_epoch SET version=version+1; END')


def ensure(db):
    present = db.execute("SELECT 1 FROM sqlite_master WHERE name='unicode_words'").fetchone()
    db.executescript(SCHEMA)
    bind_vectors(db)
    if not present or not db.execute("SELECT 1 FROM search_epoch WHERE id=1 AND version>0").fetchone():
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM search_epoch WHERE version>0').fetchone():
            db.execute('DELETE FROM unicode_words')
            db.execute('INSERT INTO unicode_words(rowid,title,loc,body) '
                       'SELECT c.id,b.path,c.loc,c.body FROM chunks c JOIN books b ON b.id=c.book')
            db.execute('UPDATE search_epoch SET version=1')


def words(query, expansions=None):
    raw = list(dict.fromkeys(re.findall(r'\w+',query.lower())))
    if not expansions:
        return raw
    more=[]
    for start in range(len(raw)):
        for end in range(start+1,min(len(raw),start+12)+1):
            more.extend(expansions.get(' '.join(raw[start:end]),()))
    return list(dict.fromkeys(raw+more))


@lru_cache(maxsize=1)
def ru_analyzer():
    try:
        import pymorphy3
        return pymorphy3.MorphAnalyzer()
    except ImportError:
        return None


@lru_cache(maxsize=512)
def inflections(term):
    if not re.fullmatch('[а-яё]+',term):
        return ()
    morph=ru_analyzer()
    if not morph or not morph.word_is_known(term):
        return ()
    parses=morph.parse(term)
    if len({a.normal_form for a in parses})!=1:
        return ()
    return tuple(sorted({form.word for a in parses for form in a.lexeme}))


def lexical(db, question, books=None, expansions=None, limit=160, *, require_all=False):
    if (books is not None and not len(books)) or not question.strip():
        return []
    args = []
    where = ''
    if books is not None:
        where = ' AND c.book IN ('+','.join('?' for _ in books)+')'
        args = list(books)
    if question.startswith('='):
        literal = question[1:]
        if not literal.strip() or not books:
            return []
        rows = db.execute('SELECT c.id FROM chunks c WHERE instr(c.body,?)>0'+where+
                          ' ORDER BY c.id LIMIT ?', [literal,*args,limit])
    else:
        terms = words(question, expansions)
        if not terms:
            return []
        expression = (' AND ' if require_all else ' OR ').join('"'+term.replace('"','""')+'"' for term in terms)
        rows = db.execute('SELECT c.id FROM unicode_words JOIN chunks c ON c.id=unicode_words.rowid '
                          'WHERE unicode_words MATCH ?'+where+' ORDER BY rank,c.id LIMIT ?',
                          [expression,*args,limit])
    return [row[0] for row in rows]


def normalize(matrix, dimensions):
    matrix=np.asarray(matrix,dtype='<f4')
    if matrix.ndim!=2 or matrix.shape[1]!=dimensions or not np.isfinite(matrix).all():
        raise ValueError('Некорректная матрица векторов')
    norms=np.linalg.norm(matrix,axis=1,keepdims=True)
    if not np.isfinite(norms).all() or (norms==0).any():
        raise ValueError('Недопустимая норма')
    return matrix/norms


def best(scores, keys, k):
    if not np.isfinite(scores).all():
        raise ValueError('Повреждены векторы')
    if len(keys)>k:
        top=np.argpartition(-scores,k-1)[:k]
        cutoff=scores[top].min()
        strict=np.flatnonzero(scores>cutoff)
        ties=np.flatnonzero(scores==cutoff)
        chosen=ties[np.argsort(keys[ties],kind='stable')[:k-len(strict)]]
        idx=np.concatenate((strict,chosen))
        keys,scores=keys[idx],scores[idx]
    order=np.lexsort((keys,-scores))
    return keys[order],scores[order]


def scan(matrix, mapping, query, books=None, k=150, block=2048):
    if k<=0 or (books is not None and not len(books)):
        return []
    if block<=0 or len(mapping)!=len(matrix):
        raise ValueError('Неверные границы сегмента')
    if matrix.ndim!=2 or mapping.ndim!=2 or mapping.shape[1]!=3:
        raise ValueError('Неверные формы матрицы и карты диапазонов')
    query=normalize([query],matrix.shape[1])[0]
    keys=np.empty(0,dtype=np.int64)
    scores=np.empty(0,dtype=np.float32)
    for i in range(0,len(matrix),block):
        rows=mapping[i:i+block]
        batch=matrix[i:i+block]
        if books is not None:
            mask=np.isin(rows[:,1],books)
            if not mask.any():
                continue
            rows,batch=rows[mask],batch[mask]
        ids,values=best(batch@query,rows[:,0],k)
        keys,scores=best(np.concatenate((scores,values)),np.concatenate((keys,ids)),k)
    return keys.tolist()


def checksum(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def build(engine):
    model=engine.embedding_version()
    if not model:
        raise ValueError('Нет локального профиля')
    root=engine.STATE/'segments'
    root.mkdir(exist_ok=True)
    name=uuid.uuid4().hex
    dimension=engine.encoder.DIMENSION
    # Cache files are never reused when a vector row changes in place.
    with tempfile.TemporaryDirectory(dir=root) as tmp, engine.database() as db:
        db.execute('BEGIN')
        epoch=db.execute('SELECT version FROM search_epoch').fetchone()[0]
        n=db.execute('SELECT count(*) FROM chunks').fetchone()[0]
        if not n or engine.vector_count(db,model)!=n or db.execute('SELECT count(*) FROM unicode_words').fetchone()[0]!=n:
            raise ValueError('Ждите полной публикации векторов и FTS')
        if db.execute('SELECT 1 FROM chunks c LEFT JOIN unicode_words u ON u.rowid=c.id '
                      'WHERE u.rowid IS NULL OR c.body IS NOT u.body LIMIT 1').fetchone():
            raise ValueError('FTS не совпадает с текущими фрагментами')
        if shutil.disk_usage(root).free<n*(dimension*4+24)+(64<<20):
            raise OSError('Недостаточно места для поколения')
        folder=Path(tmp)
        with (folder/'dense').open('wb') as dense,(folder/'ids').open('wb') as ids:
            count=0
            for key,book,span,raw in db.execute('SELECT c.id,c.book,p.span_id,v.vec FROM chunks c '
                     'JOIN chunk_passage cp ON cp.chunk_id=c.id JOIN passage p USING(passage_id) '
                     'JOIN vec v ON c.id=v.id WHERE v.model=? ORDER BY c.id',(model,)):
                engine.check()
                vec=np.frombuffer(raw,dtype='<f4')
                if len(vec)!=dimension or not np.isclose(np.linalg.norm(vec),1,atol=1e-4):
                    raise ValueError('Неверный вектор')
                dense.write(raw)
                ids.write(np.array([key,book,span],dtype='<i8').tobytes())
                count+=1
        if count!=n:
            raise ValueError('Не все диапазоны сопоставлены')
        meta=dict(epoch=epoch,profile=model,rows=n,dim=dimension,dtype='<f4',norm='l2',
                  lexical='unicode61-v1',dense=checksum(folder/'dense'),ids=checksum(folder/'ids'))
        manifest=folder/'manifest.json'
        manifest.write_text(json.dumps(meta,sort_keys=True),encoding='utf8')
        sha=checksum(manifest)
        matrix,links=open_files(folder,sha)
        if not scan(matrix,links,matrix[0],k=1):
            raise ValueError('Проверочный поиск не удался')
        del matrix,links
        engine.check()
        os.rename(folder,root/name)
        engine.check()
    publish(engine, name, epoch, model, sha)
    return name


def publish(engine, name, epoch, model, sha):
    # A directory is inert until the ready pointer is committed.
    with engine.database() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT version FROM search_epoch').fetchone()[0]!=epoch or engine.embedding_version()!=model:
            raise ValueError('Изменился каталог или модель')
        db.execute("UPDATE search_snapshot SET state='retired' WHERE state='ready'")
        db.execute("INSERT INTO search_snapshot VALUES(?,?,?,?,'ready') ON CONFLICT(name) DO UPDATE SET state='ready'",
                   (name,epoch,model,sha))


def rollback(engine, name):
    with engine.database() as db:
        row=db.execute("SELECT epoch,profile,manifest_hash FROM search_snapshot WHERE name=? AND state='retired'",
                       (name,)).fetchone()
    if not row or not re.fullmatch('[a-f0-9]{32}',name):
        raise ValueError('Такого резервного поколения нет')
    folder=engine.STATE/'segments'/name
    matrix,ids=open_files(folder,row[2])
    if not scan(matrix,ids,matrix[0],k=1):
        raise ValueError('Проверочный поиск не удался')
    publish(engine,name,*row)


def open_files(folder, sha):
    path=folder/'manifest.json'
    if checksum(path)!=sha:
        raise ValueError('Неверный манифест')
    info=json.loads(path.read_text(encoding='utf8'))
    if (type(info.get('rows')) is not int or info['rows']<=0
            or type(info.get('dim')) is not int or info['dim']<=0
            or info.get('dtype')!='<f4' or info.get('norm')!='l2'
            or info.get('lexical')!='unicode61-v1'):
        raise ValueError('Неверный контракт поколения')
    for filename,size in [('dense',info['dim']*4),('ids',24)]:
        file=folder/filename
        if file.stat().st_size!=size*info['rows'] or checksum(file)!=info[filename]:
            raise ValueError('Повреждение сегмента')
    return (np.memmap(folder/'dense',dtype='<f4',mode='r',shape=(info['rows'],info['dim'])),
            np.memmap(folder/'ids',dtype='<i8',mode='r',shape=(info['rows'],3)))


@lru_cache(maxsize=2)
def verified(folder, sha, stat, profile):
    matrix,links=open_files(folder,sha)
    if matrix.shape[1]<=0 or len(matrix)==0:
        raise ValueError('Пустой сегмент')
    meta=json.loads((folder/'manifest.json').read_text(encoding='utf8'))
    if meta['profile']!=profile or meta['norm']!='l2' or meta['dtype']!='<f4':
        raise ValueError('Несовместимый профиль матрицы')
    return matrix,links


def active(db, root, profile):
    row=db.execute("SELECT name,manifest_hash FROM search_snapshot JOIN search_epoch "
                   "ON search_epoch.version=search_snapshot.epoch WHERE profile=? AND state='ready'",
                   (profile,)).fetchone()
    if not row:
        return None
    if not re.fullmatch('[a-f0-9]{32}',row[0]):
        raise ValueError('Неверное имя поколения')
    folder=root/'segments'/row[0]
    stats=tuple((s.st_size,s.st_mtime_ns,s.st_ino) for s in
                ((folder/f).stat() for f in ('dense','ids','manifest.json')))
    return verified(folder,row[1],stats,profile)


@lru_cache(maxsize=2)
def compiled_glossary(content):
    result={}
    for line in content.decode('utf-8-sig').splitlines():
        if '=' not in line or line.startswith('['):
            continue
        left,right=line.split('=',1)
        for src,dst in ((left,right),(right,left)):
            terms=words(src)
            if terms:
                result.setdefault(' '.join(terms),set()).update(words(dst))
    return {term:tuple(sorted(values)) for term,values in result.items()}


def publish_dictionary(path, content):
    """Compile the whole UTF-8 snapshot before replacing the visible file."""
    compiled_glossary(content)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        pending=Path(tmp)/'dictionary.txt'
        with pending.open('wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending,path)


def dictionary():
    import offline
    path = offline.root/'dictionary.txt'
    try:
        return compiled_glossary(path.read_bytes())
    except (OSError, UnicodeError):
        return {}


if __name__=='__main__':
    import engine
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    actions=parser.add_mutually_exclusive_group()
    actions.add_argument('--rollback')
    actions.add_argument('--dictionary', type=Path)
    args=parser.parse_args()
    if args.dictionary:
        import offline
        publish_dictionary(offline.root/'dictionary.txt',args.dictionary.read_bytes())
        print(offline.glossary_version())
        raise SystemExit(0)
    engine.init()
    if args.rollback:
        rollback(engine,args.rollback)
        print(args.rollback)
    else:
        print(build(engine))
