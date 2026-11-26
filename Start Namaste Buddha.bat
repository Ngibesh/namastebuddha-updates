@echo off
title Namaste Buddha
cd /d %~dp0
if exist "%~dp0keepalive.ps1" (
    start "" powershell -WindowStyle Hidden -NoProfile -ExecutionPolicy Bypass -File "%~dp0keepalive.ps1"
    exit /b 0
)
where pythonw.exe >nul 2>nul
if %ERRORLEVEL%==0 (
    start "" pythonw.exe main.py
    exit /b 0
)
if exist "%~dp0dist_v48\NamasteBuddha\NamasteBuddha.exe" (
    cd /d "%~dp0dist_v48\NamasteBuddha"
    start "" "NamasteBuddha.exe"
    exit /b 0
)
if exist "%~dp0dist\NamasteBuddha\NamasteBuddha.exe" (
    cd /d "%~dp0dist\NamasteBuddha"
    start "" "NamasteBuddha.exe"
    exit /b 0
)
echo Application not found. Run build.bat first.
pause
