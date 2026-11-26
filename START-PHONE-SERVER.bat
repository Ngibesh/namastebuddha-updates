@echo off
setlocal
title Namaste Buddha - hidden services and tunnel
set "BASE=%~dp0"
set "PY=%BASE%apk\devtools\python\python.exe"

if not exist "%PY%" (
  echo Bundled Python not found: %PY%
  exit /b 2
)

echo [1/2] Starting hidden local services...
"%PY%" -B "%BASE%ops\start_services.py"
if errorlevel 1 exit /b 1

echo [2/2] Starting healthy public tunnel...
"%PY%" -B "%BASE%ops\ensure_tunnel.py" 5
if errorlevel 1 exit /b 1

echo READY. Devices discover the server automatically; no setup is needed.
exit /b 0
