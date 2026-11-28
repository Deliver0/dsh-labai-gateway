@echo off
rem ---------------------------------------------------------------------------
rem  Keep this file ASCII-only. cmd.exe parses .bat using the console code page
rem  (GBK on Chinese Windows), so UTF-8 Chinese text here breaks command parsing.
rem  All Chinese messages live in install-labai.ps1, which is UTF-8 with BOM.
rem
rem  Also: inside an if(...) block, an unescaped "(" or ")" in echo text ends
rem  the block. Use ^( ^) or avoid parentheses entirely.
rem
rem  Standalone mode: the README links straight to this single file. If
rem  install-labai.ps1 is not sitting next to it, fetch it from GitHub first.
rem ---------------------------------------------------------------------------
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Lab AI Gateway - Setup

set "REPO=Deliver0/dsh-labai-gateway"
set "BRANCH=main"

echo.
echo ==================================================
echo   Lab AI Gateway  ^|  connect DeepSeek Harness
echo ==================================================
echo.

where powershell >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Windows PowerShell not found.
  echo.
  pause
  exit /b 1
)

set "PS1=%~dp0install-labai.ps1"
if exist "%PS1%" goto :haveps

echo   First run - fetching the installer from GitHub...
echo.
call :fetch "%PS1%"
if exist "%PS1%" goto :haveps

set "PS1=%LOCALAPPDATA%\LabAI\install-labai.ps1"
if not exist "%LOCALAPPDATA%\LabAI" mkdir "%LOCALAPPDATA%\LabAI" >nul 2>nul
call :fetch "%PS1%"
if exist "%PS1%" goto :haveps

echo.
echo [ERROR] Cannot download the installer script.
echo   Ask the admin for the whole folder and run this file from
echo   inside it, or open:
echo   https://github.com/%REPO%
echo.
pause
exit /b 1

:haveps
powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
  echo --------------------------------------------------
  echo  [FAILED] See the message above.
  echo  Common causes: not on campus network, DSH not
  echo  installed, or DSH still running. Quit DSH from
  echo  the tray icon first, then run this again.
  echo --------------------------------------------------
) else (
  echo --------------------------------------------------
  echo  Done. Open DSH and pick the Lab436 group.
  echo --------------------------------------------------
)
echo.
pause
exit /b %RC%

rem ---------------------------------------------------------------------------
rem  :fetch <target> - download install-labai.ps1, return 0 when it looks sane
rem ---------------------------------------------------------------------------
:fetch
if exist "%~1" del /f /q "%~1" >nul 2>nul
curl.exe -fsSL --max-time 60 "https://raw.githubusercontent.com/%REPO%/%BRANCH%/install-labai.ps1" -o "%~1" >nul 2>nul
if exist "%~1" for %%A in ("%~1") do if %%~zA GTR 5000 goto :fetchok
curl.exe -fsSL --max-time 60 "https://github.com/%REPO%/raw/%BRANCH%/install-labai.ps1" -o "%~1" >nul 2>nul
if exist "%~1" for %%A in ("%~1") do if %%~zA GTR 5000 goto :fetchok
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/%REPO%/%BRANCH%/install-labai.ps1' -OutFile '%~1' } catch { }" >nul 2>nul
if exist "%~1" for %%A in ("%~1") do if %%~zA GTR 5000 goto :fetchok
if exist "%~1" del /f /q "%~1" >nul 2>nul
exit /b 1
:fetchok
exit /b 0
