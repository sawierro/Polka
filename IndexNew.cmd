@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "OPENBLAS_NUM_THREADS=1"
if not exist ".venv\Scripts\python.exe" (
  echo Run Setup.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -u index_new.py
set "rc=%errorlevel%"
if "%~1"=="" pause
exit /b %rc%
