@echo off
rem تشغيل البرنامج على هالكمبيوتر
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe python -m venv .venv
.venv\Scripts\python -m pip install -q -r requirements.txt
set OPEN_BROWSER=1
.venv\Scripts\python serve.py
pause
