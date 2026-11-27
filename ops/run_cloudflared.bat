@echo off
setlocal
set "TMP=F:\NamasteBuddhaERP\.tmp"
set "TEMP=F:\NamasteBuddhaERP\.tmp"
"F:\NamasteBuddhaERP\tools\cloudflared.exe" tunnel --url http://127.0.0.1:8789 --no-autoupdate --protocol http2 --edge-ip-version 4 > "F:\NamasteBuddhaERP\ops\cloudflared_supervisor.log" 2>&1
