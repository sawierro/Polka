"""Related records for the normalized form of the workspace."""
import json


TRANSLATION_FIELDS = ('translation','proposal','alignment','translationRun','generatedBy',
                      'translationSettings','translationWarnings','manual')


def create(db):
    db.execute("""CREATE TABLE desk_translations(
        folder TEXT REFERENCES workspace(folder), quote TEXT, body TEXT,
        field TEXT GENERATED ALWAYS AS ('quotes') STORED,
        PRIMARY KEY(folder,quote), FOREIGN KEY(folder,field,quote)
        REFERENCES desk_fields(folder,field,entry) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED)""")
    db.execute("""CREATE TABLE IF NOT EXISTS desk_translation_history(
        folder TEXT REFERENCES workspace(folder), quote TEXT, revision INTEGER, body TEXT,
        PRIMARY KEY(folder,quote,revision))""")
    db.execute("""CREATE TABLE desk_attempts(
        folder TEXT REFERENCES workspace(folder), card TEXT, id TEXT, position INTEGER, body TEXT,
        field TEXT GENERATED ALWAYS AS ('cards') STORED,
        PRIMARY KEY(folder,card,id), FOREIGN KEY(folder,field,card)
        REFERENCES desk_fields(folder,field,entry) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED)""")
    db.execute("""CREATE TABLE desk_lessons(
        folder TEXT REFERENCES workspace(folder), id TEXT, body TEXT, current INTEGER,
        PRIMARY KEY(folder,id))""")


def enabled(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='desk_translations'").fetchone() is not None


def dump(value):
    return json.dumps(value,ensure_ascii=False)


def translation(quote):
    return {key:quote[key] for key in TRANSLATION_FIELDS if key in quote}


def attempt_rows(entries):
    # Older attempts have neither an operation ID nor an explicit sequence.
    result={}
    for index,entry in enumerate(entries):
        candidate=str(entry.get('id') or '') if isinstance(entry,dict) else ''
        key='id:'+candidate if candidate and 'id:'+candidate not in result else f'position:{index}'
        result[key]=(index,dump(entry))
    return result


def write(db,folder,changes,previous,revision):
    """Write related rows and return fields with the related payloads removed."""
    fields=dict(changes)
    folded={key:list(value) for key,value in previous.items()}
    for field in ('quotes','cards'):
        if field not in changes:
            continue
        old={entry['entryId']:entry for entry in previous.get(field,[])}
        removed=old.keys()-{entry['entryId'] for entry in changes[field]}
        for key in removed:
            if field=='quotes':
                db.execute("DELETE FROM desk_translations WHERE folder=? AND quote=?",(folder,key))
            else:
                db.execute("DELETE FROM desk_attempts WHERE folder=? AND card=?",(folder,key))
        names=TRANSLATION_FIELDS if field=='quotes' else ('attempts',)
        def parent(entry):
            base={key:value for key,value in entry.items() if key not in names}
            if field=='cards' and 'attempts' in entry:
                base['attempts']=[]
            return base
        for entry in changes[field]:
            key=entry['entryId']
            before=old.get(key,{})
            if field=='quotes':
                current=translation(entry)
                prior=translation(before)
                if current!=prior:
                    db.execute("""INSERT OR REPLACE INTO desk_translations VALUES(?,?,?)""",
                               (folder,key,dump(current)))
                    historic={k:v for k,v in current.items() if k not in ('translationRun',)}
                    old_history={k:v for k,v in prior.items() if k not in ('translationRun',)}
                    if historic!=old_history:
                        db.execute("INSERT OR REPLACE INTO desk_translation_history VALUES(?,?,?,?)",
                                   (folder,key,revision,dump(historic)))
            else:
                old_attempts=before.get('attempts',[])
                attempts=entry.get('attempts',[])
                prior=attempt_rows(old_attempts) if isinstance(old_attempts,list) else {}
                current=attempt_rows(attempts) if isinstance(attempts,list) else {}
                db.executemany("DELETE FROM desk_attempts WHERE folder=? AND card=? AND id=?",
                               [(folder,key,k) for k in prior.keys()-current.keys()])
                db.executemany("INSERT OR REPLACE INTO desk_attempts VALUES(?,?,?,?,?)",
                               [(folder,key,k,*item) for k,item in current.items() if prior.get(k)!=item])
        fields[field]=[parent(entry) if field!='cards' or isinstance(entry.get('attempts',[]),list)
                       else entry for entry in changes[field]]
        folded[field]=[parent(entry) if field!='cards' or isinstance(entry.get('attempts',[]),list)
                       else entry for entry in previous.get(field,[])]
    lesson=fields.get('lesson')
    if 'lesson' in fields:
        db.execute("UPDATE desk_lessons SET current=0 WHERE folder=? AND current=1",(folder,))
        if isinstance(lesson,dict) and lesson.get('id'):
            db.execute("INSERT OR REPLACE INTO desk_lessons VALUES(?,?,?,1)",(folder,lesson['id'],dump(lesson)))
            fields['lesson']=None
    return fields,folded


def read(db,folder,data):
    translations={key:json.loads(body) for key,body in db.execute(
        "SELECT quote,body FROM desk_translations WHERE folder=?",(folder,))}
    for quote in data.get('quotes',[]):
        quote.update(translations.get(quote['entryId'],{}))
    cards={entry['entryId']:entry for entry in data.get('cards',[])}
    for key,body in db.execute("SELECT card,body FROM desk_attempts WHERE folder=? ORDER BY card,position",(folder,)):
        if key in cards:
            cards[key].setdefault('attempts',[]).append(json.loads(body))
    lesson=db.execute("SELECT body FROM desk_lessons WHERE folder=? AND current=1",(folder,)).fetchone()
    if lesson:
        data['lesson']=json.loads(lesson[0])
    return data
