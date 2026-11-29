# Namaste Buddha ERP - safe one-click Pages publisher.
#
# Run THIS ON YOUR OWN COMPUTER / NETWORK (not from a hosting or cloud agent).
# The Cloudflare token is IP-restricted, so it can only be used from a network
# that the token allows. The token is requested with hidden input, held only in
# process memory and the process environment, and cleared on exit. It is never
# written to a file, log, source tree or APK.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File ops\publish_from_owner_pc.ps1
#
# Recommended: first create a NEW token with "Edit Cloudflare Pages" and NO
# Client IP Address Filtering, because the previously pasted token/keys are
# exposed and should be rotated/revoked in the Cloudflare dashboard.

param([switch]$SkipCheck)

$ErrorActionPreference = 'Stop'
$Base = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Base 'apk\devtools\python\python.exe'
$Account = $env:CF_ACCOUNT_ID
if (-not $Account) { $Account = Read-Host 'Cloudflare account ID' }

$sec = Read-Host 'Cloudflare API token (input hidden)' -AsSecureString
$ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
$plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
[Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)

$env:CF_API_TOKEN = $plain.Trim()
$env:CF_ACCOUNT_ID = $Account

try {
    if (-not $SkipCheck) {
        Write-Host '--- Step 1: verify token and Pages access ---'
        & $Py (Join-Path $Base 'ops\cf_token_check.py')
        if ($LASTEXITCODE -ne 0) {
            throw 'Token check failed. Remove Client IP Address Filtering on the token, or run this script from the allowed network.'
        }
    }

    Write-Host '--- Step 2: publish universal update page + signed APK ---'
    & $Py (Join-Path $Base 'ops\pages_publish.py')
    if ($LASTEXITCODE -ne 0) { throw 'Publish failed; see the output above.' }

    Write-Host '--- Step 3: verify the live release ---'
    $ManifestPath = Join-Path $Base 'ops\published\update_manifest.json'
    $Expected = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
    Write-Host 'curl https://namaste-buddha-updates.pages.dev/update_manifest.json'
    Write-Host ("Expected version_name {0}, version_code {1}." -f $Expected.version_name, $Expected.version_code)
    Write-Host ("Expected apk_sha256 {0}" -f $Expected.apk_sha256)
}
finally {
    $plain = $null
    Remove-Item Env:CF_API_TOKEN -ErrorAction SilentlyContinue
    Remove-Item Env:CF_ACCOUNT_ID -ErrorAction SilentlyContinue
}
