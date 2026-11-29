@echo off
rem  ASCII-only, see install.bat for why.
set PYTHONUTF8=1
cd /d "%~dp0"
".venv\Scripts\python.exe" manage.py stop
timeout /t 2 >nul
