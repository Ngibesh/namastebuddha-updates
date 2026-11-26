# Namaste Buddha ERP - safe watchdog v2
# Keeps 8787 (desktop web), 8789 (phone API/PWA), and cloudflared alive.
# Unlike v1, it never kills unrelated Python processes and never exposes secrets.

param([int]$IntervalSec = 20)

# All paths derive from this script so the USB drive works on any laptop.
$Base = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Base 'apk\devtools\python\python.exe'
$PhoneScript = Join-Path $Base '_tmp_phone_start.py'
$DesktopScript = Join-Path $Base '_tmp_desktop_start.py'
$Cf = @(
  (Join-Path $Base 'tools\cloudflared.exe'),
  (Join-Path $Base 'ops\cloudflared.exe')
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Cf) {
  $cfCommand = Get-Command cloudflared.exe, cloudflared, cloudflared.cmd -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($cfCommand) { $Cf = $cfCommand.Source }
}
$LogDir = Join-Path $Base 'ops\logs'
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null

# Every 5 minutes the repair agent independently verifies the local services
# and the public tunnel, publishes a status event devices can read, then
# re-verifies. No credentials are read, written, or published here.
$GuardianIntervalSec = 300
$script:nextGuardianAt = [datetime]::MinValue
$GuardianLog = Join-Path $LogDir 'guardian_5m.log'

# Public address books read by the APK and the PWA. No credentials: these are
# already embedded in the app as public discovery topics.
$NtfyTopics = @('nb-erp-c58a1d72f3', 'nb-erp-b71d4e90a2')
$PublishIntervalSec = 300
$script:lastPublishedUrl = ''
$script:lastPublishedAt = [datetime]::MinValue

function Test-Health([int]$Port) {
  try {
    $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 3 -UseBasicParsing -ErrorAction Stop
    return ($r.StatusCode -ge 200 -and $r.StatusCode -lt 300)
  } catch { return $false }
}

function Get-ListenerPid([int]$Port) {
  $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($c) { return [int]$c.OwningProcess }
  return 0
}

function Stop-PortProcess([int]$Port) {
  $listenerPid = Get-ListenerPid $Port
  if ($listenerPid -gt 0) {
    Stop-Process -Id $listenerPid -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
  }
}

function Start-Phone {
  Stop-PortProcess 8789
  Start-Process -FilePath $Py -ArgumentList $PhoneScript -WorkingDirectory $Base -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogDir 'phone.out.log') -RedirectStandardError (Join-Path $LogDir 'phone.err.log') | Out-Null
  Start-Sleep -Seconds 6
}

function Start-DesktopWeb {
  $listenerPid = Get-ListenerPid 8787
  $proc = if ($listenerPid -gt 0) { Get-Process -Id $listenerPid -ErrorAction SilentlyContinue } else { $null }
  if ($proc -and $proc.ProcessName -eq 'NamasteBuddha') {
    # 8787 belongs to the desktop GUI; restart the GUI so login/dashboard returns.
    Stop-Process -Id $listenerPid -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    Start-Process -FilePath (Join-Path $Base 'dist_v52\NamasteBuddha\NamasteBuddha.exe') -WorkingDirectory (Join-Path $Base 'dist_v52\NamasteBuddha') | Out-Null
    Start-Sleep -Seconds 8
    return
  }
  if ($listenerPid -gt 0) { Stop-Process -Id $listenerPid -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2 }
  if (-not (Test-Path $DesktopScript)) {
    $launcherBody = 'import os,sys; os.chdir(r"' + $Base + '"); sys.path.insert(0,r"' + $Base + '"); import uvicorn; uvicorn.run("server:app",host="0.0.0.0",port=8787,timeout_graceful_shutdown=1)'
    Set-Content -Path $DesktopScript -Value $launcherBody -Encoding UTF8
  }
  Start-Process -FilePath $Py -ArgumentList $DesktopScript -WorkingDirectory $Base -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogDir 'desktop.out.log') -RedirectStandardError (Join-Path $LogDir 'desktop.err.log') | Out-Null
  Start-Sleep -Seconds 6
}

function Sync-TunnelUrl {
  $candidates = @((Join-Path $LogDir 'tunnel.out.log'), (Join-Path $LogDir 'tunnel.err.log'))
  foreach ($f in $candidates) {
    if (-not (Test-Path $f)) { continue }
    $m = Select-String -Path $f -Pattern 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' -AllMatches | Select-Object -Last 1
    if ($m) {
      $url = $m.Matches[0].Value
      Set-Content -Path (Join-Path $Base 'tunnel_url.txt') -Value $url -Encoding ASCII
      Set-Content -Path (Join-Path $Base 'public_url.txt') -Value $url -Encoding ASCII
      return $url
    }
  }
  return ''
}

function Publish-TunnelUrl {
  param([string]$Url)
  if ([string]::IsNullOrWhiteSpace($Url)) { return $false }
  $ok = $false
  foreach ($topic in $NtfyTopics) {
    try {
      $headers = @{
        'X-Title'      = 'Namaste Buddha ERP server'
        'X-Tags'       = 'link'
        'Content-Type' = 'text/plain; charset=utf-8'
      }
      Invoke-WebRequest -Uri ("https://ntfy.sh/" + $topic) -Method Post -Headers $headers -Body $Url -TimeoutSec 10 -UseBasicParsing -ErrorAction Stop | Out-Null
      $ok = $true
    } catch {
      Write-Output "[watchdog-v2] ntfy publish failed for ${topic}: $($_.Exception.Message)"
    }
  }
  return $ok
}

function Test-PublicHealth([string]$Url) {
  if ([string]::IsNullOrWhiteSpace($Url)) { return $false }
  try {
    $r = Invoke-WebRequest -Uri ($Url.TrimEnd('/') + '/health') -TimeoutSec 8 -UseBasicParsing -ErrorAction Stop
    return ($r.StatusCode -ge 200 -and $r.StatusCode -lt 300)
  } catch { return $false }
}

function Publish-AgentStatus([string]$Text, [string]$Title, [string]$Tags) {
  foreach ($topic in $NtfyTopics) {
    try {
      $headers = @{
        'X-Title'      = $Title
        'X-Tags'       = $Tags
        'Content-Type' = 'text/plain; charset=utf-8'
      }
      Invoke-WebRequest -Uri ("https://ntfy.sh/" + $topic) -Method Post -Headers $headers -Body $Text -TimeoutSec 10 -UseBasicParsing -ErrorAction Stop | Out-Null
    } catch {
      Write-Output "[guardian] status publish failed for ${topic}: $($_.Exception.Message)"
    }
  }
}

Write-Output "[watchdog-v2] started $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
while ($true) {
  if (-not (Test-Health 8789)) { Write-Output "[watchdog-v2] 8789 down; restarting"; Start-Phone }
  if (-not (Test-Health 8787)) { Write-Output "[watchdog-v2] 8787 down; restarting"; Start-DesktopWeb }

  $cfProc = Get-Process -Name cloudflared -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $cfProc) {
    Write-Output "[watchdog-v2] cloudflared down; restarting via hardened launcher"
    try { & $Py (Join-Path $Base 'ops\ensure_tunnel.py') 3 | Out-Null } catch {}
    Start-Sleep -Seconds 5
  }
  $url = Sync-TunnelUrl
  if ($url) {
    # Keep the working-now QR in step with the tunnel address. The permanent
    # QR is never touched by this regeneration.
    $liveUrlFile = Join-Path $Base 'ops\published\LIVE_UPDATE_URL.txt'
    $liveCurrent = ''
    if (Test-Path $liveUrlFile) { $liveCurrent = (Get-Content $liveUrlFile -Raw).Trim() }
    if ($liveCurrent -ne ($url + '/u')) {
      try { & $Py (Join-Path $Base 'ops\make_update_sheet.py') '--live' | Out-Null } catch {}
    }
    Write-Output "[watchdog-v2] public=$url"
    $now = Get-Date
    $changed = ($url -ne $script:lastPublishedUrl)
    $stale = (($now - $script:lastPublishedAt).TotalSeconds -ge $PublishIntervalSec)
    if ($changed -or $stale) {
      if (Publish-TunnelUrl $url) {
        $script:lastPublishedUrl = $url
        $script:lastPublishedAt = $now
        Write-Output "[watchdog-v2] published address book url=$url"
      }
    }
  }

  if ((Get-Date) -ge $script:nextGuardianAt) {
    $script:nextGuardianAt = (Get-Date).AddSeconds($GuardianIntervalSec)
    $phoneOk = Test-Health 8789
    $desktopOk = Test-Health 8787
    $publicOk = Test-PublicHealth $url
    if (-not $publicOk) {
      Write-Output '[guardian] public health failed; restarting via hardened launcher'
      Get-Process -Name cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
      Start-Sleep -Seconds 2
      try { & $Py (Join-Path $Base 'ops\ensure_tunnel.py') 3 | Out-Null } catch {}
      $url = Sync-TunnelUrl
      $publicOk = Test-PublicHealth $url
    }
    # Independent re-verification after any repair attempt.
    $phoneOk = Test-Health 8789
    $desktopOk = Test-Health 8787
    $verified = ($phoneOk -and $desktopOk -and $publicOk)
    $status = if ($verified) { 'SERVER_OK' } else { 'SERVER_DOWN' }
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $status phone=$phoneOk desktop=$desktopOk public=$publicOk url=$url"
    try { Add-Content -Path $GuardianLog -Value $line -Encoding UTF8 } catch {}
    Write-Output "[guardian] $line"
    Publish-AgentStatus $line "Namaste Buddha server $status" $(if ($verified) { 'white_check_mark' } else { 'warning' })
  }
  Start-Sleep -Seconds $IntervalSec
}
