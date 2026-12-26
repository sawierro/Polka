"""Declared profiles are never treated as measured compatibility."""
import hashlib
import json

EXECUTION={
    'qwen2.5:3b':dict(num_gpu=99),
    'qwen2.5:14b-instruct-q3_K_M':dict(num_gpu=16,num_batch=128,num_thread=4),
    'tutorrl:7b':{},
    'qwen3-tutor:4b':{},
}


def profile(model,digest,server=None,template='polka-1'):
    strong=model=='qwen2.5:14b-instruct-q3_K_M'
    identity=dict(provider='ollama',server=server,model=model,digest=digest,
                  quantization='Q3_K_M' if strong else 'Q4_K_M',template=template)
    key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    return dict(**identity,key=key,declared=['chat','schema'] if model.startswith('qwen2.5:') else ['raw','stop'],
                verified=[],unsupported=['tools'],unknown=['context','effective_parameters','tokenizer'],
                options=dict(temperature=0,num_ctx=8192,**EXECUTION[model]))


def options(model):
    if model not in EXECUTION:
        raise ValueError('Неизвестный профиль исполнения.')
    return profile(model,None)['options']
