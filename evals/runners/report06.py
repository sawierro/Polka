"""Summarize paired exact rankings without storing source passages or question text."""
import json
from pathlib import Path
from statistics import mean
from evals.metrics.passages import paired_delta


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def summarize(reports):
    base=reports['q4']
    if len(base['cases'])!=len({x['query_id'] for x in base['cases']}):
        raise ValueError('Повторы в базовом отчёте')
    result={}
    for name,r in reports.items():
        for key in ('split','corpus_sha256','labels_sha256'):
            if r[key]!=base[key]:
                raise ValueError('Несовместимые данные')
        rows=r['cases']
        item={key:r[key] for key in ('profile','digest','encoder','build_ms','summary') if key in r}
        if name!='q4':
            item['change_vs_q4']=paired_delta(base['cases'],rows)
        item['language']={}
        for pair in sorted({row['language_pair'] for row in rows}):
            group=[row for row in rows if row['language_pair']==pair and 'ndcg10' in row]
            item['language'][pair]=dict(n=len(group),ndcg10=mean(v['ndcg10'] for v in group) if group else None)
        item['scores']={row['query_id']:[row['ndcg10'],row['recall50']] if 'ndcg10' in row else None for row in rows}
        result[name]=item
    return dict(corpus_sha256=base['corpus_sha256'],labels_sha256=base['labels_sha256'],split=base['split'],results=result)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination',type=Path)
    for name in ('potion','q4','bge','e5'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    output=summarize({key:load(path) for key,path in vars(args).items() if key!='destination'})
    args.destination.write_text(json.dumps(output,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf8')
