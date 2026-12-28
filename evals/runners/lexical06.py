"""Compare four lexical controls on the frozen development questions."""
import json
from time import perf_counter
from functools import lru_cache
import re
import engine
import exact_search
from evals.runners import dense


def run(split='dev'):
    import offline
    import pymorphy3
    morph=pymorphy3.MorphAnalyzer()

    @lru_cache(maxsize=16384)
    def forms(word):
        if not re.fullmatch('[а-яё]+',word):
            return [word]
        return sorted({v.normal_form for v in morph.parse(word)})

    def lemma(text):
        return ' '.join(form for word in exact_search.words(text) for form in forms(word))

    books,cases,meta=dense.dataset()
    results={}
    with dense.snapshot(books,False) as (ids,spans,_),engine.database() as db:
        db.execute("CREATE VIRTUAL TABLE morph06 USING fts5(body,tokenize='unicode61')")
        for key,text in db.execute('SELECT id,body FROM chunks'):
            db.execute('INSERT INTO morph06(rowid,body) VALUES(?,?)',(key,lemma(text)))
        db.execute('CREATE VIRTUAL TABLE vocabulary06 USING fts5vocab(words,row)')
        db.execute("CREATE VIRTUAL TABLE probe06 USING fts5(text,tokenize='porter unicode61')")
        db.execute("INSERT INTO probe06 VALUES('данные формулы математический расчёт running')")
        db.execute('CREATE VIRTUAL TABLE probe_vocab06 USING fts5vocab(probe06,row)')
        results['porter']=[r[0] for r in db.execute('SELECT term FROM probe_vocab06')]
        def morph_hits(q,scope):
            expr=' OR '.join('"'+s+'"' for s in lemma(q).split())
            clause,params=engine.scope(scope,'c')
            return [row[0] for row in db.execute('SELECT c.id FROM morph06 JOIN chunks c ON c.id=morph06.rowid '
                        'WHERE morph06 MATCH ?'+clause+' ORDER BY rank,c.id LIMIT 50',[expr]+params)] if expr else []
        def fallback(q,scope):
            base=exact_search.lexical(db,q,scope,dictionary)
            tokens=exact_search.words(q)
            if base or len(tokens)!=1:
                return base
            return exact_search.lexical(db,q,scope,{tokens[0]:exact_search.inflections(tokens[0])})

        dictionary=exact_search.dictionary()
        for name,search in [
                ('legacy',lambda q,scope:engine.legacy_lexical(db,q,scope)),
                ('unicode',lambda q,scope:exact_search.lexical(db,q,scope)),
                ('dictionary',lambda q,scope:exact_search.lexical(db,q,scope,dictionary)),
                ('morph',morph_hits),('conservative',fallback)]:
            records=[]
            for case in cases:
                if case['split']!=split:
                    continue
                start=perf_counter()
                hits=search(case['question'],[ids[b] for b in case['allowed_revision_ids']])
                records.append(dict(query_id=case['query_id'],split=case['split'],cluster=case['cluster'],
                                    language_pair=case['language_pair'],ms=(perf_counter()-start)*1000,
                                    **dense.score(case,[spans[k] for k in hits[:50]])))
            results[name]=dense.describe(records)
    return dict(**meta,split=split,dictionary_sha256=offline.glossary_version(),wordlist='lexical_v3',pymorphy3=pymorphy3.__version__,results=results)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--split',choices=['dev','holdout'],default='dev')
    args=parser.parse_args()
    print(json.dumps(run(args.split),ensure_ascii=False,indent=2))
