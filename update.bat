@echo off
rem ---------------------------------------------------------------------------
rem  Keep this file ASCII-only. cmd.exe parses .bat using the console code page
rem  (GBK on Chinese Windows), so UTF-8 Chinese text here breaks command parsing.
rem  All Chinese messages live in install-labai.ps1, which is UTF-8 with BOM.
rem
rem  Also: inside an if(...) block, an unescaped "(" or ")" in echo text ends
rem  the block. Use ^( ^) or avoid parentheses entirely.
rem
rem  Standalone mode: if install-labai.ps1 is not sitting next to this file, pull
rem  the repo ZIP from github.com and take the script out of it. raw.githubuser-
rem  content.com is unreachable from the lab network, github.com is not.
rem ---------------------------------------------------------------------------
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Lab AI Gateway - Update

set "REPO=Deliver0/dsh-labai-gateway"
set "BRANCH=main"

echo.
echo ==================================================
echo   Lab AI Gateway - Update
echo ==================================================
echo.
echo   1. QUIT DSH FIRST. Tray icon -^> right click -^> Quit.
echo      Config is only read at startup, so it will NOT
echo      take effect while DSH is still running.
echo   2. Then run this file. Nothing to type, no new key.
echo   3. Start DSH again when it says Done.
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
echo [ERROR] Cannot download the installer from GitHub.
echo   Check that you are on the campus network, or ask the
echo   admin for the whole folder.
echo.
pause
exit /b 1

:haveps
powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Repair -Yes %*
set "RC=%ERRORLEVEL%"

echo.
if "%RC%"=="0" (
  echo Done. Start DSH again to pick up the new config.
) else (
  echo [FAILED] See the message above.
  echo If it says the key is missing, run the full installer once.
)
echo.
pause
exit /b %RC%

rem ---------------------------------------------------------------------------
rem  :fetch <target> - materialise install-labai.ps1 at <target>
rem ---------------------------------------------------------------------------
:fetch
if exist "%~1" del /f /q "%~1" >nul 2>nul
set "ZIP=%TEMP%\labai-installer.zip"
set "DIR=%TEMP%\labai-installer"
if exist "%ZIP%" del /f /q "%ZIP%" >nul 2>nul
if exist "%DIR%" rmdir /s /q "%DIR%" >nul 2>nul

curl.exe -fsSL --max-time 120 "https://github.com/%REPO%/archive/refs/heads/%BRANCH%.zip" -o "%ZIP%" >nul 2>nul
if not exist "%ZIP%" powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/%REPO%/archive/refs/heads/%BRANCH%.zip' -OutFile '%ZIP%' } catch { }" >nul 2>nul
if not exist "%ZIP%" exit /b 1

powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Expand-Archive -LiteralPath '%ZIP%' -DestinationPath '%DIR%' -Force } catch { }" >nul 2>nul
for /r "%DIR%" %%F in (install-labai.ps1) do copy /y "%%F" "%~1" >nul 2>nul

if exist "%~1" for %%A in ("%~1") do if %%~zA GTR 5000 goto :fetchok
if exist "%~1" del /f /q "%~1" >nul 2>nul
if exist "%ZIP%" del /f /q "%ZIP%" >nul 2>nul
if exist "%DIR%" rmdir /s /q "%DIR%" >nul 2>nul
exit /b 1
:fetchok
if exist "%ZIP%" del /f /q "%ZIP%" >nul 2>nul
if exist "%DIR%" rmdir /s /q "%DIR%" >nul 2>nul
exit /b 0
