@echo off
title Namaste Buddha seed sync
cd /d "%~dp0"
echo Keeping the APK data seed current (Ctrl+C to stop)...
apk\devtools\python\python.exe ops\seed_live.py
pause
