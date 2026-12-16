@echo off
rem ---------------------------------------------------------------------------
rem  Keep this file ASCII-only. cmd.exe parses .bat using the console code page
rem  (GBK on Chinese Windows), so UTF-8 Chinese text here breaks command parsing.
rem  All Chinese messages live in install-labai.ps1, which is UTF-8 with BOM.
rem
rem  Also: inside an if(...) block, an unescaped "(" or ")" in echo text ends
rem  the block. Use ^( ^) or avoid parentheses entirely.
rem
rem  ALWAYS re-fetch the installer. The old version reused install-labai.ps1
rem  sitting next to this file, so the copy downloaded on the very first run
rem  stayed there forever and every later "update" actually ran stale code.
rem  That is exactly how a fixed v1.4.1 kept reporting v1.4.0.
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

set "CACHE=%LOCALAPPDATA%\LabAI"
if not exist "%CACHE%" mkdir "%CACHE%" >nul 2>nul
set "PS1=%CACHE%\install-labai.ps1"

echo   Fetching the latest installer from GitHub...
echo.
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
rem  :fetch <target> - download install-labai.ps1 to <target>
rem  Writes to <target>.new first and only swaps it in on success, so a failed
rem  download still leaves the previous copy usable.
rem ---------------------------------------------------------------------------
:fetch
set "NEW=%~1.new"
if exist "%NEW%" del /f /q "%NEW%" >nul 2>nul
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
if exist "%SRC%" copy /y "%SRC%" "%NEW%" >nul 2>nul
if not exist "%NEW%" for /r "%DIR%" %%F in (install-labai.ps1) do copy /y "%%F" "%NEW%" >nul 2>nul

if exist "%NEW%" for %%A in ("%NEW%") do if %%~zA GTR 5000 goto :fetchok
if exist "%NEW%" del /f /q "%NEW%" >nul 2>nul
if exist "%ZIP%" del /f /q "%ZIP%" >nul 2>nul
if exist "%DIR%" rmdir /s /q "%DIR%" >nul 2>nul
exit /b 1

:fetchok
move /y "%NEW%" "%~1" >nul 2>nul
if exist "%ZIP%" del /f /q "%ZIP%" >nul 2>nul
if exist "%DIR%" rmdir /s /q "%DIR%" >nul 2>nul
exit /b 0

