@echo off
rem ---------------------------------------------------------------------------
rem  Keep this file ASCII-only. cmd.exe parses .bat using the console code page
rem  (GBK on Chinese Windows), so UTF-8 Chinese text here breaks command parsing.
rem  All Chinese messages live in install-labai.ps1, which is UTF-8 with BOM.
rem
rem  Also: inside an if(...) block, an unescaped "(" or ")" in echo text ends
rem  the block. Use ^( ^) or avoid parentheses entirely.
rem ---------------------------------------------------------------------------
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Lab AI Gateway - Setup

echo.
echo ==================================================
echo   Lab AI Gateway  ^|  connect DeepSeek Harness
echo ==================================================
echo.

where powershell >nul 2>&1
if errorlevel 1 (
  echo [ERROR] PowerShell not found.
  echo.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-labai.ps1" %*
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
