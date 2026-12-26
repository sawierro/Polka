@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
".venv\Scripts\python.exe" -c "import local_server,engine; local_server.start(); print(engine.models()); print(engine.inventory()['vectors'], 'vectors')"
if errorlevel 1 echo Check data\ollama.log for details.
pause
