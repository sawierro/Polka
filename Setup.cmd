@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" goto install
py -3.12 -c "import sys; assert sys.maxsize>2**32" >nul 2>nul
if errorlevel 1 goto pythonpath
py -3.12 -m venv .venv
if errorlevel 1 goto error
goto install
:pythonpath
python -c "import sys; assert sys.version_info[:2] in [(3,11),(3,12),(3,13)] and sys.maxsize>2**32" >nul 2>nul
if errorlevel 1 goto needpython
python -m venv .venv
if errorlevel 1 goto error
:install
echo Installing PDF, vector search and OCR dependencies...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --only-binary=:all: -r requirements.txt
if errorlevel 1 goto error
".venv\Scripts\python.exe" -c "import pypdfium2,numpy,PIL,engine; engine.init()"
if errorlevel 1 goto error
echo Ready. Launch Start.cmd. Use Models.cmd to check local models.
pause
exit /b 0
:needpython
echo Install Python 3.12 x64 from python.org with py launcher or Add Python to PATH.
pause
exit /b 1
:error
echo Setup failed. Check the message above. No administrator access needed.
pause
exit /b 1
