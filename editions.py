"""Immutable editions and exact, half-open source coordinates. No vector IDs in citations."""
import hashlib
import json
import re


SCHEMA = """
CREATE TABLE IF NOT EXISTS revision(
 revision_id INTEGER PRIMARY KEY, book_id INTEGER NOT NULL, source_sha256 TEXT NOT NULL,
 parser_version TEXT NOT NULL, ocr_version TEXT NOT NULL, text_hash TEXT NOT NULL,
 UNIQUE(book_id,source_sha256,parser_version,ocr_version,text_hash));
CREATE TABLE IF NOT EXISTS current_revision(
 book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
 revision_id INTEGER NOT NULL REFERENCES revision);
CREATE TABLE IF NOT EXISTS block(
 block_id INTEGER PRIMARY KEY, revision_id INTEGER NOT NULL REFERENCES revision,
 ordinal INTEGER NOT NULL, kind TEXT NOT NULL, parent_id INTEGER REFERENCES block,
 raw_text TEXT NOT NULL, locator TEXT NOT NULL, UNIQUE(revision_id,ordinal));
CREATE TABLE IF NOT EXISTS span(span_id INTEGER PRIMARY KEY,revision_id INTEGER NOT NULL REFERENCES revision);
CREATE TABLE IF NOT EXISTS span_part(
 span_id INTEGER REFERENCES span, ordinal INTEGER, block_id INTEGER NOT NULL REFERENCES block,
 start INTEGER NOT NULL CHECK(start>=0), end INTEGER NOT NULL CHECK(end>start), PRIMARY KEY(span_id,ordinal));
CREATE TABLE IF NOT EXISTS passage(
 passage_id INTEGER PRIMARY KEY,span_id INTEGER NOT NULL REFERENCES span,
 splitter_version TEXT NOT NULL, tokenizer_digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chunk_passage(
 chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
 passage_id INTEGER NOT NULL REFERENCES passage);
CREATE TABLE IF NOT EXISTS generation(
 generation_id INTEGER PRIMARY KEY,revision_set TEXT NOT NULL, encoder_digest TEXT NOT NULL,
 dimension INTEGER NOT NULL,dtype TEXT NOT NULL,normalization TEXT NOT NULL,
 lexical_version TEXT NOT NULL,manifest_hash TEXT UNIQUE NOT NULL,state TEXT NOT NULL);
"""


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def store(db, book, signature, sections, chunks, ocr, parser='readers-v3'):
    """Called inside the same transaction that installs the lexical rows."""
    source = signature.removeprefix('v3:')
    if not re.fullmatch('[a-f0-9]{64}', source):
        raise ValueError('Не подтверждена контрольная сумма книги')
    fingerprint = hashlib.sha256()
    for section in sections:
        fingerprint.update(json.dumps(section, ensure_ascii=False).encode())
    key = book, source, parser, ocr, fingerprint.hexdigest()
    existing = db.execute('SELECT revision_id FROM revision WHERE book_id=? AND source_sha256=? '
                          'AND parser_version=? AND ocr_version=? AND text_hash=?', key).fetchone()
    if existing:
        rev = existing[0]
    else:
        rev = db.execute('INSERT INTO revision VALUES(NULL,?,?,?,?,?)', key).lastrowid
    chunks = iter(chunks)
    import readers
    for ordinal, (loc, text, page) in enumerate(sections):
        if existing:
            block = db.execute('SELECT block_id FROM block WHERE revision_id=? AND ordinal=?',
                               (rev, ordinal)).fetchone()[0]
        else:
            locator = json.dumps(dict(label=loc, page=page or None, coordinates=None), ensure_ascii=False)
            block = db.execute('INSERT INTO block VALUES(NULL,?,?,?,NULL,?,?)',
                               (rev, ordinal, 'page' if page else 'unknown', text, locator)).lastrowid
        for start, stop in readers.split_offsets(text):
            body = text[start:stop]
            if not re.search('[a-zа-яё0-9]', body, re.I):
                continue
            row = next(chunks, None)
            if start < 0 or row is None or tuple(row[1:]) != (loc, page, body):
                raise ValueError('Разметка расходится с подтверждённым текстом')
            if existing:
                match = db.execute('SELECT passage_id FROM span_part JOIN passage USING(span_id) '
                                   'WHERE block_id=? AND start=? AND end=? AND splitter_version=?',
                                   (block, start, start+len(body), 'legacy-v3')).fetchone()
            else:
                match = None
            if match:
                passage = match[0]
            else:
                span = db.execute('INSERT INTO span VALUES(NULL,?)', (rev,)).lastrowid
                db.execute('INSERT INTO span_part VALUES(?,0,?,?,?)', (span, block, start, start+len(body)))
                passage = db.execute("INSERT INTO passage VALUES(NULL,?,'legacy-v3','unavailable')", (span,)).lastrowid
            db.execute('INSERT INTO chunk_passage VALUES(?,?)', (row[0], passage))
    if next(chunks, None) is not None:
        raise ValueError('Не все фрагменты подтверждены')
    db.execute('INSERT OR REPLACE INTO current_revision VALUES(?,?)', (book, rev))
    return rev


def original(db, span):
    rows = db.execute('SELECT raw_text,start,end FROM span_part JOIN block USING(block_id) '
                      'JOIN span USING(span_id) WHERE span_id=? AND block.revision_id=span.revision_id '
                      'ORDER BY span_part.ordinal', (span,)).fetchall()
    if not rows or any(end > len(text) for text, start, end in rows):
        raise ValueError('Диапазон недоступен')
    return ''.join(text[start:end] for text, start, end in rows)


def proposals(db, book, quote):
    """Offer every literal occurrence, including overlapping ones. Never rewrite a link."""
    if not quote:
        return []
    matches = []
    for key, text, loc in db.execute('SELECT block_id,raw_text,locator FROM block JOIN current_revision '
                                     'USING(revision_id) WHERE book_id=? ORDER BY ordinal', (book,)):
        pos = text.find(quote)
        while pos >= 0:
            end = pos+len(quote)
            left = max(0, pos-80)
            context = text[left:end+80]
            matches.append(dict(block=key, start=pos, end=end, locator=json.loads(loc),
                                prefix=pos-left, context=context))
            pos = text.find(quote, pos+1)
    return matches


def publish(db, model, dimension):
    if db.execute('SELECT 1 FROM chunks LEFT JOIN chunk_passage ON chunks.id=chunk_id '
                  'WHERE passage_id IS NULL LIMIT 1').fetchone():
        return
    rows = db.execute('SELECT book_id,revision_id FROM current_revision ORDER BY book_id').fetchall()
    if not rows or len(rows) != db.execute('SELECT count(*) FROM books WHERE n>0').fetchone()[0]:
        return
    revisions = json.dumps([tuple(row) for row in rows])
    contract = revisions, model, dimension, 'float32-le', 'l2', 'fts5-v3'
    db.execute("INSERT OR IGNORE INTO generation VALUES(NULL,?,?,?,?,?,?,?,'ready')",
               (*contract, digest(json.dumps(contract))))

def quote_status(db, item):
    book, quote = item.get('book'), item.get('original')
    if type(book) is not int or not isinstance(quote, str) or not quote:
        raise ValueError('Нужны книга и точная цитата.')
    row = db.execute('SELECT revision_id,source_sha256 FROM current_revision JOIN revision '
                     'USING(revision_id,book_id) WHERE book_id=?', (book,)).fetchone()
    if not row:
        return dict(status='unavailable', matches=[])
    matches = proposals(db, book, quote)
    if not matches:
        status = 'unavailable'
    elif len(matches)>1:
        status = 'ambiguous'
    elif item.get('signature') == 'v3:'+row[1]:
        status = 'verified'
    else:
        status = 'proposed'
    return dict(status=status, revision=row[0], matches=matches)


def migrate(engine, book):
    """Re-read the verified source outside the write lock. Commit a whole book or nothing."""
    with engine.database() as db:
        row = db.execute('SELECT path,signature,ocr,n FROM books WHERE id=?', (book,)).fetchone()
        if not row or not row['n']:
            return 'unavailable'
        if db.execute('SELECT 1 FROM current_revision WHERE book_id=?', (book,)).fetchone():
            return 'already'
    path = engine.BOOKS / row['path']
    stamp = engine.file_stamp(path)
    if not stamp or engine.digest(path) != row['signature']:
        return 'source-changed'
    stats = dict(ocr=0, thin=0)
    def progress(*args):
        engine.check()
    if row['ocr']:
        from contextlib import closing
        cache = engine.STATE/'pages.sqlite3'
        if not cache.is_file():
            return 'requires-ocr-snapshot'
        key = row['signature']+(':en5' if ' EN ' in path.name else '')
        with closing(engine.sqlite3.connect(cache.as_uri()+'?mode=ro', uri=True)) as pages:
            pages.execute('BEGIN')
            def cached_page(number):
                match = pages.execute('SELECT text FROM pages WHERE signature=? AND page=?',
                                      (key,number)).fetchone()
                if not match:
                    raise ValueError(f'Нет подтверждённого OCR для страницы {number}')
                return match[0]
            sections = list(engine.readers.pdf(path, True, progress, stats, cached_page=cached_page))
            if stats['ocr'] != row['ocr']:
                return 'requires-ocr-snapshot'
    else:
        sections = list(engine.readers.read(path, False, progress, stats))
    if engine.file_stamp(path) != stamp or engine.digest(path) != row['signature']:
        return 'source-changed'
    with engine.database() as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM books WHERE id=? AND path=? AND signature=? AND n=?',
                          (book, row['path'], row['signature'], row['n'])).fetchone():
            return 'source-changed'
        if db.execute('SELECT 1 FROM current_revision WHERE book_id=?', (book,)).fetchone():
            return 'already'
        rows = db.execute('SELECT id,loc,page,body FROM chunks WHERE book=? ORDER BY id', (book,))
        store(db, book, row['signature'], sections, rows, 'lines-v3' if row['ocr'] else 'none')
    return 'verified'


def main():
    import engine
    engine.init()
    with engine.database() as db:
        books = [r[0] for r in db.execute('SELECT id FROM books ORDER BY id')]
    for book in books:
        try:
            status = migrate(engine, book)
        except (ValueError, OSError) as exc:
            status = f'unavailable: {exc}'
        print(book, status, flush=True)


if __name__ == '__main__':
    main()
