@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -X utf8 app.py --chrome
if errorlevel 1 pause
