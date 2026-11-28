Set wmi = GetObject("winmgmts:\\.\root\cimv2")
Set procClass = wmi.Get("Win32_Process")
Set startup = wmi.Get("Win32_ProcessStartup")
Set cfg = startup.SpawnInstance_
cfg.ShowWindow = 0
py = "F:\NamasteBuddhaERP\apk\devtools\python\pythonw.exe"
script = "F:\NamasteBuddhaERP\ops\tunnel_supervisor.py"
cmd = py & " " & script
rc = procClass.Create(cmd, Null, cfg, pid)
WScript.Echo "CREATE_RC=" & rc & " PID=" & pid
