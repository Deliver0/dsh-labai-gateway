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

rem  Always fetch a fresh copy into %LOCALAPPDATA%\LabAI first.
rem  The old version ran %~dp0install-labai.ps1 whenever it was present, which
rem  meant a folder extracted months ago kept installing that months-old script
rem  no matter how many times it was re-run. Same trap that made a fixed
rem  v1.4.1 keep reporting v1.4.0 through update.bat.
rem  A local copy is still accepted as a fallback, so handing out the whole
rem  folder to a machine with no GitHub access keeps working.
set "PS1=%LOCALAPPDATA%\LabAI\install-labai.ps1"
if not exist "%LOCALAPPDATA%\LabAI" mkdir "%LOCALAPPDATA%\LabAI" >nul 2>nul

echo   Fetching the installer from GitHub...
echo.
call :fetch "%PS1%"
if exist "%PS1%" goto :haveps

if not exist "%~dp0install-labai.ps1" goto :nofallback
echo   GitHub unreachable - using the copy next to this file.
echo.
set "PS1=%~dp0install-labai.ps1"
goto :haveps

:nofallback
echo.
echo [ERROR] Cannot download the installer from GitHub.
echo   Check that you are on the campus network, or ask the
echo   admin for the whole folder.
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
rem  :fetch <target> - materialise install-labai.ps1 at <target>
rem ---------------------------------------------------------------------------
:fetch
rem Unique temp name per run: a leftover labai-installer folder from an
rem earlier failed run used to make for /r pick up a stale install-labai.ps1.
set "TAG=%RANDOM%"
set "ZIP=%TEMP%\labai-installer-%TAG%.zip"
set "DIR=%TEMP%\labai-installer-%TAG%"

curl.exe -fsSL --max-time 120 "https://github.com/%REPO%/archive/refs/heads/%BRANCH%.zip" -o "%ZIP%" >nul 2>nul
if not exist "%ZIP%" powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/%REPO%/archive/refs/heads/%BRANCH%.zip' -OutFile '%ZIP%' } catch { }" >nul 2>nul
if not exist "%ZIP%" exit /b 1

powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Expand-Archive -LiteralPath '%ZIP%' -DestinationPath '%DIR%' -Force } catch { }" >nul 2>nul
rem GitHub archive has one top-level folder named <repo>-<branch>. Take the
rem script from there; only fall back to a recursive search if that misses.
set "SRC=%DIR%\dsh-labai-gateway-main\install-labai.ps1"
if exist "%SRC%" copy /y "%SRC%" "%~1" >nul 2>nul
if not exist "%~1" for /r "%DIR%" %%F in (install-labai.ps1) do copy /y "%%F" "%~1" >nul 2>nul

if exist "%~1" for %%A in ("%~1") do if %%~zA GTR 5000 goto :fetchok
if exist "%~1" del /f /q "%~1" >nul 2>nul
if exist "%ZIP%" del /f /q "%ZIP%" >nul 2>nul
if exist "%DIR%" rmdir /s /q "%DIR%" >nul 2>nul
exit /b 1

:fetchok
if exist "%ZIP%" del /f /q "%ZIP%" >nul 2>nul
if exist "%DIR%" rmdir /s /q "%DIR%" >nul 2>nul
exit /b 0

