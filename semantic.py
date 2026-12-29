"""Local Qwen3 embeddings. Only queries receive a retrieval instruction."""
import hashlib
import json
import re

NAME = 'qwen3-embedding:8b-q4_K_M'
DIMENSION = 4096
BYTES = DIMENSION * 4
CONTEXT = 2048
BATCH = 8
INSTRUCTION = 'Instruct: Retrieve passages from books that answer the question.\nQuery: '


# The imported profile pins both the document encoder and the local query encoder.
BF16_PREFIX = 'qwen3-embedding:8b-bf16/'
F16_PREFIX = 'qwen3-embedding:8b-f16/'
REMOTE_PREFIXES = (BF16_PREFIX, F16_PREFIX)


class InvalidEmbedding(ValueError):
    pass


def encoding_contract(digest):
    return json.dumps([digest, DIMENSION, CONTEXT, INSTRUCTION, 'float32-le-l2-v1'])


def version(tags, *, name=NAME, quantization='Q4_K_M'):
    """Bind the index to the model manifest and the complete encoding contract."""
    matches = [m for m in tags if isinstance(m, dict) and m.get('name') == name]
    if len(matches) != 1:
        return None
    item = matches[0]
    details = item.get('details')
    digest = item.get('digest')
    if (item.get('remote_model') or item.get('remote_host') or item.get('model', name) != name
            or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest)
            or not isinstance(details, dict)
            or (quantization is not None and (details.get('family') != 'qwen3'
                                              or details.get('quantization_level') != quantization))):
        return None
    contract = encoding_contract(digest)
    return name + ':' + hashlib.sha256(contract.encode()).hexdigest()


def encode(texts, *, query=False, name=NAME, transport=None):
    import numpy as np

    if not texts or any(not isinstance(text, str) or not text.strip() for text in texts):
        raise ValueError('Нужен непустой текст для построения векторов.')
    inputs = [INSTRUCTION + text for text in texts] if query else list(texts)
    request = dict(model=name, input=inputs, truncate=False, options={'num_ctx': CONTEXT})
    if transport is None:
        import engine
        from llm.gateway import local_slot
        with local_slot:
            response = engine.ollama('embed', request, timeout=600)
    else:
        response = transport('embed', request)
    if not isinstance(response, dict) or response.get('model') != name or response.get('error'):
        raise ValueError('Ollama вернул ответ другой модели или ошибку.')
    rows = response.get('embeddings')
    if not isinstance(rows, list) or len(rows) != len(inputs) or any(
            not isinstance(row, list) or len(row) != DIMENSION
            or any(type(x) not in (int, float) for x in row) for row in rows):
        raise ValueError('Неверное число или размерность векторов модели.')
    with np.errstate(over='ignore', invalid='ignore'):
        matrix = np.asarray(rows, dtype='<f4')
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or (norms == 0).any():
        raise InvalidEmbedding('Сервер вернул нулевой или некорректный вектор.')
    return matrix / norms
