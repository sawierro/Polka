"""Install verified tutor weights in Polka's local Ollama store."""
from pathlib import Path
import hashlib
import os
import subprocess
import sys
import engine
import local_server

MODELS = {
    'qwen3-tutor:4b': ('noir1112/Qwen3-4B-Tutor-GGUF', 'Qwen3-4B-Tutor-Q4_K_M.gguf',
                       2497280544, '20a159127db62e363dbc8e27b4b31fd351a6c57d355c2799962466f5a67bbee8'),
    'tutorrl:7b': ('mradermacher/TutorRL-7B-GGUF', 'TutorRL-7B.Q4_K_M.gguf',
                   4683075264, '672514a866beabd5a524675c570dd9dca2e5e416c1c22859930869ac7d998fa7')
}


def install(name):
    repo, filename, size, expected = MODELS[name]
    folder = engine.ROOT / 'models'
    path = folder / filename
    if not path.exists() or path.stat().st_size < size:
        subprocess.run(['curl.exe', '-fL', '--retry', '3', '-C', '-',
                        f'https://huggingface.co/{repo}/resolve/main/{filename}', '-o', str(path)], check=True)
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError(f'Ошибка проверки SHA-256: {path}')
    local_server.start()
    spec = folder / (name.split(':')[0]+'.Modelfile')
    spec.write_text(f'FROM ./{filename}\nPARAMETER num_ctx 4096\n',encoding='utf8')
    env = dict(os.environ, OLLAMA_HOST=engine.OLLAMA.split('/api')[0])
    subprocess.run([str(folder/'ollama'/'ollama.exe'),'create',name,'-f',str(spec)],
                   cwd=folder,env=env,check=True)
    if name not in {m['name'] for m in engine.ollama('tags')['models']}:
        raise RuntimeError('Модель не зарегистрирована: '+name)
    print(name,'OK')


if __name__ == '__main__':
    for model in sys.argv[1:] or MODELS:
        install(model)
