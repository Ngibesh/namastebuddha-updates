# Namaste Buddha ERP - finalize iOS cloud build on Windows
# Run in PowerShell after installing Git and logging into GitHub (git credential manager/browser).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
  Write-Error "Git is not installed or not in PATH. Install Git for Windows first: https://git-scm.com/download/win"
}

Write-Host "== Git status =="
git status

$files = @(
  ".github/workflows/build-ios.yml",
  ".github/workflows/ios-build.yml",
  "ios-native/NamasteBuddha.xcodeproj/project.pbxproj",
  "ios-native/Info.plist",
  "ios-native/NamasteBuddha.entitlements",
  "ios-native/Package.swift",
  "ops/test_release_pipeline.py",
  "ops/FINALIZE_IOS_WINDOWS.ps1"
)
$existing = @()
foreach ($f in $files) { if (Test-Path (Join-Path $root $f)) { $existing += $f } }

Write-Host "== Adding files =="
git add @existing
git status

Write-Host "== Committing =="
git commit -m "Add Namaste Buddha iOS cloud build workflow (Windows->GitHub Actions)"  ; if ($LASTEXITCODE -ne 0) { Write-Host "Nothing to commit or commit failed; check status above." }

Write-Host "== Remote =="
git remote -v
Write-Host "If no remote is configured, run:"
Write-Host "  git remote add origin https://github.com/<YOUR_USER>/<YOUR_REPO>.git"
Write-Host "Then push:"
Write-Host "  git push -u origin main"
Write-Host "After push: GitHub -> Actions -> Build iOS IPA (Namaste Buddha) -> Run workflow -> unsigned -> download artifact -> sideload with Sideloadly."
