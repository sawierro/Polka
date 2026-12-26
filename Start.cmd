@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "OPENBLAS_NUM_THREADS=1"
if exist ".venv\Scripts\python.exe" goto local
py -3.12 -c "import sys" >nul 2>nul
if errorlevel 1 goto base
py -3.12 app.py
goto end
:base
python app.py
goto end
:local
".venv\Scripts\python.exe" app.py
:end
if errorlevel 1 pause
