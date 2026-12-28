@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "OLLAMA_HOST=127.0.0.1:11439"
set "OLLAMA_MODELS=%CD%\models"
".venv\Scripts\python.exe" -B -m local_server
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -B -c "import engine, sys; sys.exit(0 if engine.embedding_version() else 1)"
if errorlevel 1 (
    ".\models\ollama\ollama.exe" pull qwen3-embedding:8b-q4_K_M
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -B -c "import engine, sys; v=engine.embedding_version(); sys.exit(1) if not v else print(v); print(engine.make_vectors(['test']).shape)"
if errorlevel 1 goto failed
echo Qwen3 Embedding 8B is ready. Start Polka or run app.py --embed.
pause
exit /b 0
:failed
echo Installation or model check failed. See the error above.
pause
exit /b 1
