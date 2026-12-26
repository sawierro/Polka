"""Multilingual Model2Vec inference on CUDA, with bounded batch memory."""
import gpu
import cupy as cp
import numpy as np
from tokenizers import Tokenizer
from safetensors import safe_open
from pathlib import Path
from functools import lru_cache
from threading import Lock

load_lock = Lock()

folder = Path(__file__).parent / "models/potion"
name = "potion-multilingual-128M"

@lru_cache(maxsize=1)
def load(version):
    tokenizer = Tokenizer.from_file(str(folder/"tokenizer.json"))
    with safe_open(str(folder/"model.safetensors"), framework="numpy") as f:
        # Finish the upload before closing the memory-mapped weights. The first
        # load can run in the background indexer or in a search request.
        matrix = cp.asarray(f.get_tensor("embeddings"),blocking=True)
    return tokenizer, matrix

def encode(texts):
    with load_lock:
        from engine import embedding_version
        tokenizer, matrix = load(embedding_version())
    rows = tokenizer.encode_batch(texts, add_special_tokens=False)
    ids = [[i for i in row.ids if i != tokenizer.token_to_id("<unk>")] or [0] for row in rows]
    offsets = np.cumsum([0]+[len(row) for row in ids],dtype=np.int32)
    tokens = cp.asarray(np.fromiter((i for row in ids for i in row),dtype=np.int32))
    # One CUDA thread per output coordinate. Avoid materializing all token vectors.
    pool = cp.RawKernel("""
    extern "C" __global__ void pool(const float *table, const int *ids,
                                    const int *starts, float *out) {
        int row = blockIdx.x;
        int col = threadIdx.x;
        float value = 0;
        for (int k = starts[row]; k < starts[row+1]; ++k)
            value += table[ids[k]*256+col];
        out[row*256+col] = value;
    }
    ""","pool")
    vectors = cp.empty((len(ids),256),dtype=cp.float32)
    pool((len(ids),),(256,),(matrix,tokens,cp.asarray(offsets),vectors))
    vectors /= cp.maximum(cp.sqrt((vectors*vectors).sum(axis=1,keepdims=True)),1e-12)
    return vectors.get()
