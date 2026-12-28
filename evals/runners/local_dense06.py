"""Offline dev comparison. Accept only hash-verified files, never run remote model code."""
import argparse
import json
import os
from time import perf_counter
from pathlib import Path
import numpy as np

import engine
from evals.runners import dense
from exact_search import normalize, checksum

PROFILES = {
    'bge-m3': ('5617a9f61b028005a4858fdac845db406aefb181','cls','','','pytorch_model.bin'),
    'multilingual-e5-large': ('3d7cfbdacd47fdda877c5cd8a79fbcc4f2a574f3','mean','query: ','passage: ','model.safetensors'),
}


class LocalEncoder:
    def __init__(self, name):
        os.environ['HF_HUB_OFFLINE']='1'
        os.environ['TRANSFORMERS_OFFLINE']='1'
        os.environ['TOKENIZERS_PARALLELISM']='false'
        import torch
        import transformers
        from transformers import XLMRobertaModel, PreTrainedTokenizerFast, XLMRobertaConfig
        folder=engine.ROOT/'models'/name
        revision,pool,qprefix,dprefix,weight=PROFILES[name]
        data=json.loads((folder/'manifest.json').read_text(encoding='utf8'))
        files={f['rfilename']:f for f in data['siblings']}
        if data['sha']!=revision:
            raise ValueError('Неверная версия модели')
        for file in ('tokenizer.json',weight):
            if checksum(folder/file)!=files[file]['lfs']['sha256']:
                raise ValueError('Файл не прошёл контрольную сумму')
        torch.set_num_threads(2)
        self.tokenizer=PreTrainedTokenizerFast.from_pretrained(str(folder),local_files_only=True)
        config=XLMRobertaConfig.from_json_file(str(folder/'config.json'))
        self.model=XLMRobertaModel(config,add_pooling_layer=False)
        if weight.endswith('.bin'):
            state=torch.load(folder/weight,map_location='cpu',weights_only=True,mmap=True)
        else:
            from safetensors.torch import load_file
            state=load_file(folder/weight,device='cpu')
        # Older Transformers stored this deterministic buffer in the checkpoint.
        if 'embeddings.position_ids' in state:
            saved=state.pop('embeddings.position_ids')
            if not torch.equal(saved,self.model.embeddings.position_ids):
                raise ValueError('Некорректные позиции модели')
        self.model.load_state_dict({k:v for k,v in state.items() if not k.startswith('pooler.')},strict=True)
        self.model.eval()
        self.torch=torch
        self.profile=dict(model=name,revision=revision,pooling=pool,query=qprefix,document=dprefix,
                          tokenizer=checksum(folder/'tokenizer.json'),weights=checksum(folder/weight),
                          torch=torch.__version__,transformers=transformers.__version__,device='cpu',
                          dimensions=1024,window=512,normalize='l2')

    def encode_queries(self, texts):
        return self.encode(texts,'query')

    def encode_passages(self, texts):
        return self.encode(texts,'document')

    def encode(self,texts,side):
        if not texts or any(not t.strip() for t in texts):
            raise ValueError('Пустой запрос или документ')
        batch=self.tokenizer([self.profile[side]+s for s in texts],padding=True,truncation=False,return_tensors='pt',
                             return_token_type_ids=False)
        self.profile['longest_'+side]=max(self.profile.get('longest_'+side,0),batch.input_ids.shape[1])
        if batch.input_ids.shape[1]>self.profile['window']:
            raise ValueError('Превышено окно модели. Усечение запрещено')
        with self.torch.inference_mode():
            states=self.model(**batch).last_hidden_state
            mask=batch.attention_mask.unsqueeze(-1)
            raw=states[:,0] if self.profile['pooling']=='cls' else (states*mask).sum(1)/mask.sum(1)
            return normalize(raw.cpu().numpy(),self.profile['dimensions'])


def evaluate(name, split='dev'):
    encoder=LocalEncoder(name)
    revisions,cases,meta=dense.dataset()
    with dense.snapshot(revisions,False) as (_,mapping,_):
        with engine.database() as db:
            rows=db.execute('SELECT id,body FROM chunks ORDER BY id').fetchall()
        spans=[mapping[r['id']] for r in rows]
        texts=[r['body'] for r in rows]
    start=perf_counter()
    parts=[]
    for pos in range(0,len(texts),4):
        parts.append(encoder.encode_passages(texts[pos:pos+4]))
        print('passages',pos+len(parts[-1]),flush=True)
    if not parts or sum(map(len,parts))!=len(spans):
        raise ValueError('Неполная разметка документов')
    matrix=np.vstack(parts)
    build_ms=(perf_counter()-start)*1000
    results=[]
    for case in cases:
        if case['split']!=split:
            continue
        start=perf_counter()
        query=encoder.encode_queries([case['question']])[0]
        record=dense.rank(case,spans,matrix,query)
        record['ms']=round((perf_counter()-start)*1000,3)
        results.append(record)
    return dict(**meta,profile=encoder.profile,build_ms=build_ms,summary=dense.describe(results),
                cases=results,split=split)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model',choices=PROFILES)
    parser.add_argument('output',type=Path)
    parser.add_argument('--split',choices=['dev','holdout'],default='dev')
    args=parser.parse_args()
    report=evaluate(args.model,args.split)
    with args.output.open('x',encoding='utf8') as f:
        json.dump(report,f,allow_nan=False)
    print(report['summary'])
