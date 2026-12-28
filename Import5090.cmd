@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" -X utf8 -u transfer5090.py import
set "result=%errorlevel%"
if not "%result%"=="0" echo Failed. See details above.
pause
exit /b %result%
