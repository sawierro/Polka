"""Start a project-local, loopback-only Ollama instance on demand."""
import os
import subprocess
import time
import engine

def start():
    try:
        engine.ollama("tags",timeout=1)
        return
    except ValueError:
        pass
    base = engine.ROOT / "models"
    env = dict(os.environ, OLLAMA_HOST="127.0.0.1:11439", OLLAMA_MODELS=str(base),
               OLLAMA_NO_CLOUD="1", OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS="1",
               OLLAMA_CONTEXT_LENGTH="8192", CUDA_VISIBLE_DEVICES="0")
    log = engine.STATE/"ollama.log"
    with log.open("ab") as out:
        proc = subprocess.Popen([str(base/"ollama/ollama.exe"),"serve"],env=env,
                                stdout=out,stderr=out,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    for _ in range(60):
        try:
            engine.ollama("tags",timeout=1)
            return
        except ValueError:
            if proc.poll() is not None:
                break
            time.sleep(.25)
    raise RuntimeError(f"Ошибка запуска Ollama. Журнал {log}")

if __name__=="__main__":
    start()
