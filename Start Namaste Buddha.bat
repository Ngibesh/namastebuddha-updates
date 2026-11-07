@echo off
title Namaste Buddha
cd /d %~dp0
if exist "%~dp0keepalive.ps1" (
    start "" powershell -WindowStyle Hidden -NoProfile -ExecutionPolicy Bypass -File "%~dp0keepalive.ps1"
) else if exist "%~dp0dist\NamasteBuddha\NamasteBuddha.exe" (
    cd /d "%~dp0dist\NamasteBuddha"
    start "" "NamasteBuddha.exe"
) else (
    echo Application not found. Run build.bat first.
    pause
)
