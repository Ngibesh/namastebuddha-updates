$ErrorActionPreference = 'SilentlyContinue'
$ProjectDir = 'D:\NamasteBuddhaERP'
$ExeDir = Join-Path $ProjectDir 'dist\NamasteBuddha'
$Exe = Join-Path $ExeDir 'NamasteBuddha.exe'
$Flag = Join-Path $ProjectDir 'normal_exit.flag'
$Log = Join-Path $ProjectDir 'keepalive.log'
$attempts = 0

function Write-Log([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -Path $Log -Value $line -Encoding UTF8
}

while ($true) {
    if (Test-Path $Flag) { Remove-Item -Path $Flag -Force -ErrorAction SilentlyContinue }
    Write-Log 'starting Namaste Buddha'
    $proc = Start-Process -FilePath $Exe -WorkingDirectory $ExeDir -PassThru
    $proc.WaitForExit()
    Write-Log ("exited code={0}" -f $proc.ExitCode)
    if (Test-Path $Flag) {
        Write-Log 'normal close; watcher stopped'
        break
    }
    $attempts += 1
    if ($attempts -ge 10) {
        Write-Log 'stopped after repeated unexpected exits'
        break
    }
    Start-Sleep -Seconds 1
}
