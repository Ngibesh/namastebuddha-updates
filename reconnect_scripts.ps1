# Namaste Buddha ERP — Robust reconnect/watchdog script (desktop/phone services)
# Idempotent. Polls health endpoints and restarts dead services if needed.
param([int]$IntervalSec=20, [int]$MaxRestartsPerCycle=3)

# Resolve every path from this script so the same USB drive works on any laptop.
$Base = $PSScriptRoot
$ScriptRoot = $PSScriptRoot
$PythonExe = Join-Path $Base 'apk\devtools\python\python.exe'
if (-not (Test-Path $PythonExe)) { $PythonExe = 'python' }

function Get-HealthOK($url, $timeoutSec=2){
  try {
    $r = Invoke-WebRequest -Uri $url -TimeoutSec $timeoutSec -UseBasicParsing -ErrorAction Stop
    return ($r.StatusCode -ge 200 -and $r.StatusCode -lt 300)
  } catch { return $false }
}

function Get-TunnelStatus(){
  try {
    $p = Get-Process -Name cloudflared -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $p) { return @{ Running=$false; Alive=$false; Reason='cloudflared process not found' } }
    $alive = Get-HealthOK "http://127.0.0.1:8789/health" 3
    return @{ Running=$true; Alive=$alive; Reason=(if($alive){'healthy'}else{'cloudflared alive but server health failed'}) }
  } catch { return @{ Running=$false; Alive=$false; Reason=$_.Exception.Message } }
}

function Stop-StaleProjectPython {
  # Only stop OUR services; never kill unrelated Python processes on the laptop.
  $mine = Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$Base*" -and ($_.CommandLine -like '*8789*' -or $_.CommandLine -like '*server:app*') }
  foreach ($p in $mine) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Resolve-Cloudflared {
  $candidates = @(
    (Join-Path $Base 'cloudflared.exe'),
    (Join-Path $env:USERPROFILE 'cloudflared.exe'),
    'C:\Program Files\cloudflared\cloudflared.exe'
  )
  $found = Get-Command cloudflared -ErrorAction SilentlyContinue
  if ($found) { $candidates += $found.Source }
  foreach ($c in $candidates) { if ($c -and (Test-Path $c)) { return $c } }
  return $null
}

Write-Output "[reconnect] start $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') base=$Base"
$restartCount = 0
while ($true){
  # 1) phone server 8789
  if (-not (Get-HealthOK "http://127.0.0.1:8789/health")){
    Write-Output "[reconnect] $(Get-Date -Format 'HH:mm:ss') phone server 8789 down; restarting..."
    Stop-StaleProjectPython
    Start-Process -FilePath $PythonExe -ArgumentList "-u","-c","import uvicorn; uvicorn.run('server:app',host='0.0.0.0',port=8789,workers=1,timeout_graceful_shutdown=1)" -WorkingDirectory $Base -WindowStyle Hidden
    Start-Sleep -Seconds 4
  }

  # 2) desktop server 8787
  if (-not (Get-HealthOK "http://127.0.0.1:8787/health")){
    if ($restartCount -lt $MaxRestartsPerCycle){
      Write-Output "[reconnect] $(Get-Date -Format 'HH:mm:ss') desktop 8787 down; restarting..."
      $script = (Join-Path $Base "_tmp_desktop_start.py")
      $content = "import os,sys; os.chdir(r`"$Base`"); sys.path.insert(0,r`"$Base`"); import uvicorn; uvicorn.run(`"server:app`",host=`"0.0.0.0`",port=8787,timeout_graceful_shutdown=1)"
      New-Item -Path $script -ItemType File -Value $content -Force | Out-Null
      Start-Process -FilePath $PythonExe -ArgumentList $script -WindowStyle Hidden
      $restartCount++
      Start-Sleep -Seconds 5
    }
  }

  # 3) cloudflared tunnel health
  if (-not (Get-TunnelStatus).Alive){
    $cfl = Resolve-Cloudflared
    if (-not $cfl) {
      Write-Output "[reconnect] $(Get-Date -Format 'HH:mm:ss') cloudflared binary not found; tunnel restart skipped"
    } else {
      Write-Output "[reconnect] $(Get-Date -Format 'HH:mm:ss') tunnel health failed; restarting cloudflared..."
      $staleCf = Get-CimInstance Win32_Process -Filter "Name = 'cloudflared.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*8789*' }
      foreach ($p in $staleCf) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
      $cfout = Join-Path $ScriptRoot 'tunnel.log'
      $cferr = Join-Path $ScriptRoot 'tunnel_err_reconnect.log'
      Start-Process -FilePath $cfl -ArgumentList "tunnel","--url","http://127.0.0.1:8789","--no-autoupdate" -WorkingDirectory $Base -WindowStyle Hidden -RedirectStandardOutput $cfout -RedirectStandardError $cferr
      Start-Sleep -Seconds 5
    }
  }

  Start-Sleep -Seconds $IntervalSec
}
