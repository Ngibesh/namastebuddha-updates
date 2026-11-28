Set objWMIService = GetObject("winmgmts:\\.\root\cimv2")
Set objStartup = objWMIService.Get("Win32_ProcessStartup")
Set objConfig = objStartup.SpawnInstance_
objConfig.ShowWindow = 0
Set objProcess = objWMIService.Get("Win32_Process")
binary = "F:\NamasteBuddhaERP\tools\cloudflared.exe"
logFile = "F:\NamasteBuddhaERP\ops\cloudflared_tunnel.log"
command = "cmd.exe /c " & Chr(34) & binary & " tunnel --url http://127.0.0.1:8789 --no-autoupdate --protocol http2 --edge-ip-version 4 >> " & logFile & " 2>&1" & Chr(34)
errReturn = objProcess.Create(command, Null, objConfig, intProcessID)
WScript.Echo "PID=" & intProcessID & " RETURN=" & errReturn
