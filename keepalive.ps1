$ErrorActionPreference = 'SilentlyContinue'
$ProjectDir = 'D:\NamasteBuddhaERP'
$ExeDir = Join-Path $ProjectDir 'dist\NamasteBuddha'
$Exe = Join-Path $ExeDir 'NamasteBuddha.exe'
$Flag = Join-Path $ProjectDir 'normal_exit.flag'
$Log = Join-Path $ProjectDir 'keepalive.log'
$failures = 0

function Write-Log([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -Path $Log -Value $line -Encoding UTF8
}

function Launch-App {
    # Prefer the signed Python interpreter: the unsigned frozen EXE is being
    # terminated by the OS after a few minutes, while the identical source app
    # launched through pythonw.exe stays running. Fall back to the EXE.
    $pythonw = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($pythonw) {
        return Start-Process -FilePath $pythonw.Source -ArgumentList 'main.py' -WorkingDirectory $ProjectDir -PassThru
    }
    return Start-Process -FilePath $Exe -WorkingDirectory $ExeDir -PassThru
}

Write-Log 'keepalive started'
while ($true) {
    if (Test-Path $Flag) { Remove-Item -Path $Flag -Force -ErrorAction SilentlyContinue }
    Write-Log 'starting Namaste Buddha'
    $proc = Launch-App
    $proc.WaitForExit()
    Write-Log ("exited code={0}" -f $proc.ExitCode)
    if (Test-Path $Flag) {
        Write-Log 'normal close; watcher stopped'
        break
    }
    $failures += 1
    $delay = [Math]::Min(1 * $failures, 5)
    Write-Log ("unexpected exit; restarting in {0}s (attempt {1})" -f $delay, $failures)
    Start-Sleep -Seconds $delay
}
