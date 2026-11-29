@echo off
rem  ASCII-only, see install.bat for why.
set PYTHONUTF8=1
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo.
  echo   Not installed yet. Run install.bat first.
  echo.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" setkey.py
echo.
pause
