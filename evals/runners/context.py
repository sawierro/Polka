"""Measure beginning/end recall near Polka's configured Ollama context limit."""
import argparse
import json
import secrets

import engine
from llm import gateway, registry
from llm.validation import strict_json


def probe(model, sizes):
    digest=engine.models().get(model) if model in registry.EXECUTION and model in (engine.CHAT,engine.STRONG) else None
    if not digest:
        tags=engine.ollama('tags').get('models',[])
        item=next((x for x in tags if x.get('name')==model and x.get('digest')
                   and not x.get('remote_model') and not x.get('remote_host')),None)
        if not item:
            raise ValueError('Установите проверяемую локальную модель.')
        digest=item['digest']
    options=dict(engine.inference_options(model),num_predict=96)
    raw=model in ('tutorrl:7b','qwen3-tutor:4b')
    endpoint='generate' if raw else 'chat'
    version=engine.ollama('version').get('version')
    cases=[]
    for size in sizes:
        markers=[secrets.token_hex(4),secrets.token_hex(4)]
        prompt=(f"Первый код {markers[0]}. Запомни его.\n"+(" группа наблюдений"*(size//36))+
                f"\nВторой код {markers[1]}. Верни только JSON с двумя строками first и last, "
                "дословно скопировав коды в исходном порядке.")
        req=dict(model=model,options=options,stream=False,format='json')
        if raw:
            req.update(raw=True,prompt='<|im_start|>user\n'+prompt+'<|im_end|>\n<|im_start|>assistant\n')
        else:
            req.update(messages=[dict(role='user',content=prompt)])
        case=dict(payload_chars=len(prompt),configured_window=options['num_ctx'])
        with gateway.operation() as op:
            try:
                case['reserved_input'],case['reserved_output']=gateway.reserve_local(req)
                reply=engine.generate_local(endpoint,req,timeout=360)
                body=strict_json(reply['response'] if raw else reply['message']['content'])
                case.update(first_ok=isinstance(body,dict) and body.get('first')==markers[0],
                            last_ok=isinstance(body,dict) and body.get('last')==markers[1],
                            prompt_tokens=reply.get('prompt_eval_count'),output_tokens=reply.get('eval_count'))
            except ValueError as error:
                case['error']=str(error)
        cases.append(case)
    return dict(model=model,digest=digest,ollama=version,endpoint=endpoint,cases=cases)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model',choices=tuple(registry.EXECUTION))
    parser.add_argument('--sizes',nargs='+',type=int,default=[500,2000,4500,6500,7600,8200])
    args=parser.parse_args()
    if any(not 1<=size<=20000 for size in args.sizes):
        parser.error('Размер должен быть от 1 до 20 000.')
    print(json.dumps(probe(args.model,args.sizes),ensure_ascii=False,indent=2))
