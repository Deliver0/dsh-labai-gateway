@echo off
rem ---------------------------------------------------------------------------
rem  Keep this file ASCII-only. cmd.exe parses .bat using the console code page
rem  (GBK on Chinese Windows, 437 elsewhere), so non-ASCII text here breaks
rem  command parsing on machines with a different locale.
rem ---------------------------------------------------------------------------
title Lab AI Gateway - Setup

rem Elevate: firewall rules and the logon task need admin rights.
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Administrator rights required - asking for elevation...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

cd /d "%~dp0"
echo.
echo Starting setup...
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
if %errorlevel% neq 0 (
    echo.
    echo Setup failed. Send the error above to the admin.
    pause
)
