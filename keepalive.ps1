$ErrorActionPreference = 'SilentlyContinue'
$ProjectDir = $PSScriptRoot
$ExeDir = Join-Path $ProjectDir 'dist_v50\NamasteBuddha'
$Exe = Join-Path $ExeDir 'NamasteBuddha.exe'
if (-not (Test-Path $Exe)) {
    $ExeDir = Join-Path $ProjectDir 'dist_v48\NamasteBuddha'
    $Exe = Join-Path $ExeDir 'NamasteBuddha.exe'
}
if (-not (Test-Path $Exe)) {
    $ExeDir = Join-Path $ProjectDir 'dist\NamasteBuddha'
    $Exe = Join-Path $ExeDir 'NamasteBuddha.exe'
}
$Flag = Join-Path $ProjectDir 'normal_exit.flag'
$Log = Join-Path $ProjectDir 'keepalive.log'
$failures = 0

function Write-Log([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -Path $Log -Value $line -Encoding UTF8
}

function Launch-App {
    # Run the frozen desktop build. If it is missing, fall back to the known
    # development interpreter rather than whatever pythonw.exe happens to be
    # first on PATH (an unrelated program on some machines).
    if (Test-Path $Exe) {
        return Start-Process -FilePath $Exe -WorkingDirectory $ExeDir -PassThru
    }
    $pythonw = Join-Path $ProjectDir 'apk\devtools\python\pythonw.exe'
    if (Test-Path $pythonw) {
        return Start-Process -FilePath $pythonw -ArgumentList 'main.py' -WorkingDirectory $ProjectDir -PassThru
    }
    throw "Namaste Buddha executable not found: $Exe"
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
