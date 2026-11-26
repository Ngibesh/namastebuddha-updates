# Opens the exact Cloudflare Pages deployment page and the prepared upload folder
# side by side, so the owner only has to drag the folder into the upload box.
$ErrorActionPreference = 'Stop'

$folder = Join-Path (Split-Path -Parent $PSScriptRoot) 'ops\published\pages_upload'
$url = 'https://dash.cloudflare.com/?to=/:account/pages/view/namaste-buddha-updates/deployments/new'

if (-not (Test-Path -LiteralPath $folder)) {
    throw "Upload folder missing: $folder"
}

Start-Process $url
Start-Process explorer.exe -ArgumentList "`"$folder`""

Write-Host 'OPENED_URL=' $url
Write-Host 'OPENED_FOLDER=' $folder
Write-Host 'NEXT=Create a new deployment -> Production -> drag folder -> Deploy site'
