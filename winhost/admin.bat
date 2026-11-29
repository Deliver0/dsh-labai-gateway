@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

title Lab AI Gateway - Admin Panel

if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] .venv not found. Run setup.ps1 first.
  pause
  exit /b 1
)
if not exist "config.json" (
  echo [ERROR] config.json not found.
  pause
  exit /b 1
)

echo.
echo ==========================================================
echo   Lab AI Gateway - Admin Panel
echo ==========================================================
echo.

set "NEED_START=0"
curl.exe -s -f --noproxy "*" -o nul --max-time 2 http://127.0.0.1:8800/healthz
if errorlevel 1 set "NEED_START=1"

if "%NEED_START%"=="1" (
  echo   Gateway is not running. Starting it in a minimized window...
  rem Use manage.py start: it decides whether to trust X-Forwarded-For, per config.json
  start "LabAI Gateway" /min ".venv\Scripts\python.exe" manage.py start
) else (
  echo   Gateway is already running.
)

rem Wait up to 15s for the gateway to answer before opening the browser.
set /a TRIES=0
:waitloop
curl.exe -s -f --noproxy "*" -o nul --max-time 2 http://127.0.0.1:8800/healthz
if not errorlevel 1 goto ready
set /a TRIES+=1
if %TRIES% geq 15 goto notready
timeout /t 1 /nobreak >nul
goto waitloop
:notready
echo   [WARN] Gateway did not answer within 15s. Check the minimized window for errors.
:ready

".venv\Scripts\python.exe" -c "import json;print(json.load(open('config.json',encoding='utf-8'))['admin_token'])" > "%TEMP%\labai_admin_token.txt" 2>nul
set "TOKEN="
set /p TOKEN=<"%TEMP%\labai_admin_token.txt"
del "%TEMP%\labai_admin_token.txt" >nul 2>nul

if not defined TOKEN (
  echo [ERROR] Cannot read admin_token from config.json.
  pause
  exit /b 1
)

echo   Opening admin panel in your browser...
echo   Close this window anytime; the gateway keeps running.
echo.
start "" "http://127.0.0.1:8800/admin?token=%TOKEN%"
timeout /t 3 /nobreak >nul
exit /b 0
