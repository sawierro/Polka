"""Run from the root with python -m evals.runners.retrieval."""
import json
from pathlib import Path
import platform
import statistics
import tempfile
import time
import tracemalloc
from unittest.mock import patch
import engine
from evals.metrics.ranking import metrics


def run(rerank=False):
    results=[]
    for line in Path('evals/datasets/retrieval.jsonl').read_text(encoding='utf8').splitlines():
        case=json.loads(line)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch.multiple(engine,BOOKS=root/'books',STATE=root/'data',DB=root/'data/test.db',term_index={}):
                engine.init()
                for name,body in case['materials'].items():
                    (engine.BOOKS/name).write_text(body,encoding='utf8')
                (engine.BOOKS/'excluded.txt').write_text(case['question'],encoding='utf8')
                engine.index()
                ids=[b['id'] for b in engine.inventory()['books'] if b['path'] in case['allowed']]
                tracemalloc.start()
                start=time.perf_counter()
                kwargs={'reranking':True} if rerank else {}
                hits=engine.retrieval(case['question'],ids,False,scoped=True,**kwargs)['items']
                elapsed=time.perf_counter()-start
                peak=tracemalloc.get_traced_memory()[1]
                tracemalloc.stop()
                order=[x['path'] for x in hits]
                if set(order)&set(case['forbidden']):
                    raise RuntimeError('Scope violation')
                results.append(dict(id=case['id'],split=case['split'],**metrics(order,set(case['required']),3),
                                    ms=round(elapsed*1000,3),peak_python_bytes=peak))
    return dict(runtime=platform.python_version(),mode='rerank' if rerank else 'lexical',k=3,
                median_ms=statistics.median(r['ms'] for r in results),cases=results)


if __name__=='__main__':
    import sys
    print(json.dumps(run("--rerank" in sys.argv),indent=2))
