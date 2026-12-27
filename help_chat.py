"""Read-only, local help retrieval. The returned steps are verbatim manual text."""
from functools import lru_cache
from pathlib import Path
from threading import Lock
import re

ROOT = Path(__file__).resolve().parent
LOAD = Lock()
MIN_SCORE = 0.51


def sections():
    groups = (ROOT / 'help.md').read_text('utf-8-sig').split('\n## ')[1:]
    for group in groups:
        title, aliases, body = group.strip().split('\n', 2)
        yield title, [title, *aliases.removeprefix('Запросы: ').split(' | ')], body.strip()


def normalize(value):
    return re.sub(r'[^а-яa-z0-9]+', ' ', value.casefold().replace('ё','е')).strip()


class Manual:
    def __init__(self):
        import numpy as np
        from tokenizers import Tokenizer
        from safetensors import safe_open
        folder = ROOT / 'models' / 'potion'
        self.tokenizer = Tokenizer.from_file(str(folder/'tokenizer.json'))
        with safe_open(str(folder/'model.safetensors'), framework='numpy') as weights:
            self.table = weights.get_tensor('embeddings')
        self.articles = list(sections())
        if not self.articles:
            raise ValueError('Пустая справка')
        self.keys = [(i, key) for i, (_, keys, _) in enumerate(self.articles) for key in keys]
        self.matrix = np.stack([self.vector(key) for _, key in self.keys])

    def vector(self, value):
        import numpy as np
        ids = self.tokenizer.encode(normalize(value), add_special_tokens=False).ids
        if not ids:
            return np.zeros(self.table.shape[1],dtype=np.float32)
        row = self.table[ids].mean(axis=0)
        return row / max(np.linalg.norm(row),1e-12)

    def lookup(self, question):
        scores = self.matrix @ self.vector(question)
        best = {}
        for (index, _), score in zip(self.keys,scores):
            best[index] = max(best.get(index,0), float(score))
        # An explicit product name is more specific than a generic action such as saving.
        words=set(normalize(question).split())
        for i,(title,_,_) in enumerate(self.articles):
            if any(w in words for w in re.findall('[a-z]{3,}',title.lower())):
                best[i]+=0.12
        ranked = sorted(best,key=best.get,reverse=True)
        if best[ranked[0]] < MIN_SCORE:
            return []
        return [dict(title=self.articles[i][0],text=self.articles[i][2])
                for i in ranked[:3] if best[i]>=max(MIN_SCORE,best[ranked[0]]-0.16)]


@lru_cache(maxsize=1)
def load():
    return Manual()


def catalog():
    return {'articles':[{'title':title,'text':body} for title,_,body in sections()]}


def ask(question):
    if not isinstance(question,str) or not 1<=len(question.strip())<=500:
        raise ValueError('Введите вопрос до 500 символов.')
    if not normalize(question):
        return {'articles':[]}
    try:
        with LOAD:
            manual=load()
    except Exception as exc:
        raise ValueError('Не удалось загрузить potion-multilingual-128M. Проверьте папку models/potion и установку зависимостей.') from exc
    return {'articles':manual.lookup(question)}
