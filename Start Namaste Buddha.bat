@echo off
title Namaste Buddha
cd /d %~dp0dist\NamasteBuddha
if exist "NamasteBuddha.exe" (
    start "" "NamasteBuddha.exe"
) else (
    echo Application not found. Run build.bat first.
    pause
)
