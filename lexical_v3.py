"""Frozen Porter baseline and v3 write compatibility for existing vectors and FTS."""
import re
from pathlib import Path


def scope(ids, alias):
    from engine import scope as select_scope
    return select_scope(ids, alias)


# Word forms for Russian plus English Porter stemming in FTS5.
stop=set('как где почему что это за для при со по об о на ко от не или без во бы и а с к в у из ли через если когда будет быть что такое чем какой каком какая какое какие какому про где ли мне нам нужно нужно можно найти объясни расскажи покажи разница между есть они он она их ее мы ты я оно сделать делать означает значит тот этот а также был были этом этой те тому чем того так надо чем после до как то тому об этом вот how what is are it in on as of a an the or for and why does do was which please can explain about with from where to show find by when if me'.split())
suffixes=re.compile(r'(?:иями|ией|иям|иях|ий|ями|ыми|ими|ого|ему|ому|его|овам|ый|ой|ая|ые|ое|ую|ей|ом|ем|ия|ию|ие|ии|ев|ов|ам|ям|ах|ях|ым|им|ться|ется|ются|ать|ить|аны|ами|ть|ы|и|а|у|е|о|я|ю|ь)$')
def tokens(s):
    out=[]
    for w in re.findall(r'[a-zа-я0-9]+',s.lower().replace('ё','е')):
        if w in stop or len(w)>100:continue
        if re.search('[а-я]',w) and len(w)>4:
            new=suffixes.sub('',w)
            if len(new)>2:w=new
        out.append(w)
    return out

pairs=[
    ('дисперсия','variance'),('среднего','среднее','средним','средняя','mean','average'),('отклонение','deviation'),
    ('регрессия','regression'),('вероятность','probability'),('выборка','sample'),
    ('распределение','distribution'),('производная','derivative'),('наклон','slope'),
    ('корреляция','correlation'),('смещение','bias'),('график','plot'),
    ('классификация','classification'),('кластер','кластеризация','clustering'),
    ('обучение','learning'),('статистика','statistics'),('гипотеза','hypothesis'),
    ('эксперимент','experiment'),('ослепление','blinding'),('эмбеддинг','embedding'),
    ('вектор','vector'),('признак','feature'),('память','memory'),
    ('рецептор','receptor'),('агонист','agonist'),('агонизм','agonism'),
    ('частичный','partial'),('резерв','spare'),('аффинность','affinity'),
    ('связывание','binding'),('фермент','enzyme'),('белок','protein'),
    ('ген','gene'),('клетка','cell'),('энтропия','entropy'),('функция','function'),
    ('событие','event'),('случайный','random'),('квадрат','square'),('взвешенный','weighted'),
    ('предел','limit'),('градиент','gradient'),('ошибка','error'),('частота','frequency'),
    ('линейный','linear'),('прямая','линия','line'),('добавление','добавить','добавлять','add'),
    ('стратификация','stratification'),('кластерный','кластер','cluster'),('квадратичный','quadratic')]
def glossary_pairs():
    import offline
    for terms in offline.glossary().values():
        for en,ru in terms.items():
            if len(tokens(en))==len(tokens(ru))==1:
                yield en,ru

pairs.extend(glossary_pairs())
groups=[[tokens(w)[0] for w in group] for group in pairs]
alias={}
for group in groups:
    for word in group:
        alias[word] = list(dict.fromkeys(alias.get(word,[])+group))

def phrase(text):return ' '.join(tokens(text))
def build_term_index():
    import offline
    lookup = {}
    for topic in offline.glossary().values():
        for en,ru in topic.items():
            first,second = tuple(tokens(en)),tuple(tokens(ru))
            if first and second:
                lookup.setdefault(first,set()).add(second)
                lookup.setdefault(second,set()).add(first)
    return lookup

term_index = build_term_index()
question_fillers = {"работает","работают","работа","применяется","называется","определяется","означает",
                    "поясни","покажи","смысл","чего","используется","отличается","what","why","when","use",
                    "does","explain","meanings","example","give","describe","would","do","we","it","used"}

def keywords(q):
    words=tokens(q)
    return [t for t in words if t not in question_fillers] or words

def term_hits(con,q,ids):
    # Look up the complete concept before considering its parts (e.g. gradient descent).
    words = keywords(q)[:22]
    phrases = []
    for i in range(len(words)):
        for end in range(min(i+8,len(words)),i+1,-1):
            key = tuple(words[i:end])
            if key in term_index:
                phrases.extend([key,*sorted(term_index[key])])
                break
    if not phrases:
        return []
    clause,args = scope(ids,"c")
    pattern = " OR ".join('"'+ " ".join(seq) +'"' for seq in dict.fromkeys(phrases))
    sql = """SELECT c.id FROM words JOIN chunks c ON c.id=words.rowid
             WHERE words MATCH ? """+clause+" ORDER BY bm25(words,0.12,1.3,1) LIMIT 90"
    return [r[0] for r in con.execute(sql,[pattern]+args)]

def legacy_lexical(con,query,ids):
    terms=list(dict.fromkeys(keywords(query)))[:22]
    if not terms:return []
    clause,args=scope(ids,'c')
    def find(words):
        pattern=' OR '.join('"'+s+'"' for s in words)
        return con.execute('SELECT c.id,c.body,c.loc,bm25(words,0.2,1.3,1) AS score FROM words JOIN chunks c ON c.id=words.rowid WHERE words MATCH ?'+clause+' ORDER BY score LIMIT 160',[pattern]+args).fetchall()
    full=terms+list(dict.fromkeys(z for x in terms for z in alias.get(x,[]) if z not in terms))
    rows=find(full)
    ranks=[]
    for row in rows:
        have=set(tokens(row['body']+' '+row['loc']))
        match=sum(1 if t in have else .76 if set(alias.get(t,[]))&have else 0 for t in terms)
        # Prefer passages that cover multiple concepts in the question.
        factor=(.28+match/len(terms))**1.65
        ranks.append(((-row['score']+.01)*factor,row['id']))
    return [i for _,i in sorted(ranks,reverse=True)]
