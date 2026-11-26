@echo off
setlocal
title Namaste Buddha - phone server
set "SYS=%SystemRoot%\System32"
set "PY=D:\NamasteBuddhaERP\apk\devtools\python\python.exe"
set "LAUNCHER=D:\NamasteBuddhaERP\start_mobile_server.py"
if not exist "%LAUNCHER%" set "LAUNCHER=C:\Users\acer\start_mobile_server.py"
set "TUNNEL=C:\Users\acer\cloudflared.exe"
set "WATCHDOG=C:\Users\acer\cloudflared_watchdog.ps1"

"%SYS%\netstat.exe" -ano | "%SYS%\findstr.exe" ":8789" | "%SYS%\findstr.exe" "LISTENING" >nul
if errorlevel 1 (
  echo [1/4] Starting phone server on port 8789 ...
  start "namaste-phone-server" /MIN "%PY%" "%LAUNCHER%"
  "%SYS%\timeout.exe" /t 6 /nobreak >nul
) else (
  echo [1/4] Phone server already running on 8789.
)

"%SYS%\tasklist.exe" /FI "IMAGENAME eq cloudflared.exe" /NH | "%SYS%\findstr.exe" /I "cloudflared.exe" >nul
if errorlevel 1 (
  echo [2/4] Starting Cloudflare tunnel ...
  start "namaste-tunnel" /MIN "%TUNNEL%" tunnel --url http://127.0.0.1:8789 --no-autoupdate --protocol http2 --edge-ip-version 4 --logfile C:\Users\acer\cloudflared.log
  "%SYS%\timeout.exe" /t 12 /nobreak >nul
  echo       New tunnel started.
) else (
  echo [2/4] Tunnel already running.
)

echo [3/4] Making sure the self-healing watchdog is running ...
start "" /MIN "%SYS%\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "C:\Users\acer\start_watchdog.ps1"

for /f "tokens=2 delims=:" %%A in ('"%SYS%\ipconfig.exe" ^| "%SYS%\findstr.exe" /C:"IPv4 Address"') do set "LANIP=%%A"
set "LANIP=%LANIP: =%"
if "%LANIP%"=="" set "LANIP=127.0.0.1"
echo [4/4] This PC on the Wi-Fi network: http://%LANIP%:8789
start "" "http://%LANIP%:8789/devices"
exit /b 0
