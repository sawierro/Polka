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
        case=dict(requested_size=size,payload_bytes=len(prompt.encode()),payload_chars=len(prompt),configured_window=options['num_ctx'])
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
                case['delivery']=gateway.diagnostics(op.id)[-1]['delivery'] if gateway.diagnostics(op.id) else 'NOT_SENT'
        cases.append(case)
    return dict(model=model,digest=digest,ollama=version,endpoint=endpoint,cases=cases)


def measure_server_window(model):
    """Measure synthetic marker recall directly on the local server."""
    settings=engine.inference_options(model)
    target=settings['num_ctx']-192
    count=target//2
    samples=[]
    for _ in range(4):
        a,b=secrets.token_hex(4),secrets.token_hex(4)
        prompt=f'First code {a}. '+(' observed group'*count)+f' Last code {b}. Return both codes as JSON first and last.'
        request=dict(model=model,stream=False,format='json',options=dict(settings,num_predict=96))
        if model in (engine.CHAT,engine.STRONG):
            endpoint='chat'
            request.update(messages=[dict(role='user',content=prompt)])
        else:
            endpoint='generate'
            request.update(raw=True,prompt='<|im_start|>user\n'+prompt+'<|im_end|>\n<|im_start|>assistant\n')
        tags=engine.ollama('tags')['models']
        matches=[item for item in tags if item['name']==model]
        if (len(matches)!=1 or not matches[0].get('digest') or matches[0].get('remote_host')
                or matches[0].get('remote_model') or model not in registry.EXECUTION):
            raise ValueError('Нужна установленная локальная модель.')
        reply=engine.ollama(endpoint,request,timeout=420)
        tokens=reply.get('prompt_eval_count')
        if type(tokens)!=int or tokens<=0:
            raise ValueError('Отсутствует число входных токенов.')
        content=reply['response'] if endpoint=='generate' else reply['message']['content']
        try:
            result=strict_json(content) if reply.get('done_reason')=='stop' else {}
        except ValueError:
            result={}
        samples.append(dict(input_tokens=tokens,output_tokens=reply.get('eval_count'),
                            payload_bytes=len(prompt.encode()),repeats=count,
                            first_ok=isinstance(result,dict) and result.get('first')==a,
                            last_ok=isinstance(result,dict) and result.get('last')==b,
                            finish=reply.get('done_reason')))
        if abs(tokens-target)<=64 or tokens>=settings['num_ctx']-96:
            break
        count=min(16000,max(1,round(count*target/tokens)))
    return samples


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model',choices=tuple(registry.EXECUTION))
    parser.add_argument('--sizes',nargs='+',type=int,default=[500,2000,4500,6500,7600,8200])
    parser.add_argument('--server-window',action='store_true',
                        help='Отдельно измерить окно локального сервера на синтетических кодах')
    args=parser.parse_args()
    if any(not 1<=size<=20000 for size in args.sizes):
        parser.error('Размер должен быть от 1 до 20 000.')
    report=probe(args.model,args.sizes)
    if args.server_window:
        report['server_window']=measure_server_window(args.model)
    print(json.dumps(report,ensure_ascii=False,indent=2))
