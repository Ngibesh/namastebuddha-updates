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

"%~dp0apk\devtools\python\python.exe" -m PyInstaller NamasteBuddha.spec --clean --noconfirm --distpath dist_v50 --workpath build_pyinstaller_v50
if errorlevel 1 (
    echo [FAIL] Build failed.
    pause
    exit /b 1
)

if exist "%~dp0dist_v50\NamasteBuddha\NamasteBuddha.exe" (
    echo [OK] Built: %~dp0dist_v50\NamasteBuddha\NamasteBuddha.exe
) else (
    echo [FAIL] Expected executable was not created.
    pause
    exit /b 1
)

powershell -NoProfile -Command "$WS=New-Object -ComObject WScript.Shell;$SC=$WS.CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Namaste Buddha ERP.lnk');$SC.TargetPath='%~dp0dist_v50\NamasteBuddha\NamasteBuddha.exe';$SC.WorkingDirectory='%~dp0dist_v50\NamasteBuddha';$SC.IconLocation='%~dp0namaste.ico';$SC.Description='Namaste Buddha Motor Driving Center ERP';$SC.Save();Write-Host '  [OK] Desktop shortcut created: Namaste Buddha ERP.lnk'"

echo Build complete.
pause
