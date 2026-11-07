@echo off
title Namaste Buddha - Build
setlocal
cd /d %~dp0

echo Building Namaste Buddha desktop executable...
if not exist "%~dp0namaste.ico" (
    echo [FAIL] Missing namaste.ico. Run the icon generation step first.
    pause
    exit /b 1
)

python -m PyInstaller NamasteBuddha.spec --clean --noconfirm
if errorlevel 1 (
    echo [FAIL] Build failed.
    pause
    exit /b 1
)

if exist "%~dp0dist\NamasteBuddha\NamasteBuddha.exe" (
    echo [OK] Built: %~dp0dist\NamasteBuddha\NamasteBuddha.exe
) else (
    echo [FAIL] Expected executable was not created.
    pause
    exit /b 1
)

powershell -NoProfile -Command "$WS=New-Object -ComObject WScript.Shell;$SC=$WS.CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Namaste Buddha.lnk');$SC.TargetPath='%~dp0dist\NamasteBuddha\NamasteBuddha.exe';$SC.WorkingDirectory='%~dp0dist\NamasteBuddha';$SC.IconLocation='%~dp0namaste.ico';$SC.Save();Write-Host '  [OK] Desktop shortcut created: Namaste Buddha.lnk'"

echo Build complete.
pause
