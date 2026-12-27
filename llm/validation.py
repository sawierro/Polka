"""Validation boundary for non-streaming Ollama responses."""
import json
import hashlib
from . import jobs
from .contracts import Failure, Status
from . import gateway


def unique_object(pairs):
    result = {}
    for key,value in pairs:
        if key in result:
            raise ValueError('Повтор поля JSON')
        result[key] = value
    return result


def invalid_constant(_):
    raise ValueError('Недопустимое число JSON')


def strict_json(value):
    return json.loads(value,object_pairs_hook=unique_object,parse_constant=invalid_constant)


class EmptyArray(ValueError):
    """An otherwise valid structured response needs more items."""


def validate(value,schema):
    kind = schema['type']
    if type(value) is not {'array':list,'object':dict,'integer':int,'boolean':bool,'string':str}[kind]:
        raise ValueError('Неверный тип ответа модели')
    if 'enum' in schema and value not in schema['enum']:
        raise ValueError('Недопустимое значение ответа')
    if kind=='string' and len(value)>schema.get('maxLength',len(value)):
        raise ValueError('Слишком длинная строка ответа')
    if kind == 'array':
        if len(value)<schema.get('minItems',0):
            raise EmptyArray('Недостаточно элементов')
        if len(value)>schema.get('maxItems',1000):
            raise ValueError('Слишком много элементов')
        for item in value:
            validate(item,schema['items'])
    if kind == 'object':
        if not set(schema['required']) <= value.keys() <= schema['properties'].keys():
            raise ValueError('Неверные поля ответа модели')
        for key,item in value.items():
            validate(item,schema['properties'][key])


def local_call(transport,endpoint,request,timeout):
    model = request['model']
    tags = transport('tags',timeout=2)
    items = tags.get('models') if isinstance(tags,dict) else None
    matches = [x for x in items if isinstance(x,dict) and x.get('name')==model] if isinstance(items,list) else []
    if (len(matches)!=1 or not matches[0].get('digest') or matches[0].get('remote_host')
            or matches[0].get('remote_model')):
        raise ValueError('Локальность модели не подтверждена. Проверьте установку модели в Ollama.')
    job=jobs.active.get()
    if job:
        version=hashlib.sha256(json.dumps([1,endpoint,matches[0]['digest'],request],sort_keys=True).encode()).hexdigest()
        step=gateway.attempt.get()['attempt']
        prior=job.prior(step,version)
        if prior is not None:
            gateway.log('RESTORED')
            return prior
    gateway.sent()
    reply = transport(endpoint,request,timeout=timeout)
    if isinstance(reply,dict):
        message=reply.get('message')
        if reply.get('refusal') or (isinstance(message,dict) and message.get('refusal')):
            raise Failure(Status.REFUSED,'Модель отказалась отвечать.')
        if reply.get('done_reason')=='length':
            raise Failure(Status.TRUNCATED,'Ответ не завершён из-за ограничения длины.')
        state=gateway.attempt.get()
        if state is not None:
            for field in ('prompt_eval_count','eval_count'):
                state[field]=reply.get(field) if type(reply.get(field)) is int else None
    if (not isinstance(reply,dict) or reply.get('done') is not True or reply.get('done_reason')!='stop'
            or reply.get('model',model)!=model or reply.get('error')):
        raise ValueError('Нет подтверждения завершения ответа модели.')
    message = reply.get('message') if endpoint=='chat' else reply
    if (not isinstance(message,dict) or (endpoint=='chat' and message.get('role')!='assistant')
            or any(obj.get(k) for obj in (message,reply) for k in ('tool_calls','function_call','refusal'))):
        raise ValueError('Ответ отклонён. Вызов инструментов запрещён.')
    content = message.get('content' if endpoint=='chat' else 'response')
    if not isinstance(content,str) or not content.strip():
        raise ValueError('Нет текста ответа модели.')
    schema = request.get('format')
    if schema:
        parsed = strict_json(content)
        if isinstance(schema,dict):
            validate(parsed,schema)
    if job:
        job.record(step,version,reply)
    return reply
