Set objWMIService = GetObject("winmgmts:\\.\root\cimv2")
Set objStartup = objWMIService.Get("Win32_ProcessStartup")
Set objConfig = objStartup.SpawnInstance_
objConfig.ShowWindow = 0
Set objProcess = objWMIService.Get("Win32_Process")
command = "cmd.exe /c " & Chr(34) & "F:\NamasteBuddhaERP\android-native\run_build_detached.bat" & Chr(34)
errReturn = objProcess.Create(command, Null, objConfig, intProcessID)
WScript.Echo "PID=" & intProcessID & " RETURN=" & errReturn
