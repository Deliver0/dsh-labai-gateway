@echo off
rem ---------------------------------------------------------------------------
rem  ASCII-only on purpose: cmd.exe parses .bat with the console code page.
rem  Chinese messages come from install-labai.ps1 (UTF-8 with BOM).
rem ---------------------------------------------------------------------------
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Lab AI Gateway - Repair

echo.
echo ==================================================
echo   Gateway changed IP? Run this to find it again.
echo ==================================================
echo.
echo   Reuses the key saved last time - nothing to type.
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-labai.ps1" -Repair -Yes %*
set "RC=%ERRORLEVEL%"

echo.
if "%RC%"=="0" (
  echo Fixed. Restart DSH to take effect.
) else (
  echo [FAILED] Gateway not found.
  echo Check: on campus network? gateway machine powered on?
)
echo.
pause
exit /b %RC%
