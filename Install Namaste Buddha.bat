@echo off
title Namaste Buddha Installer
setlocal
set "SOURCE=%~dp0dist_v48\NamasteBuddha"
set "DEST=C:\Namaste Buddha\NamasteBuddha"
if not exist "%SOURCE%\NamasteBuddha.exe" (
    echo Application files not found next to this installer.
    echo Expected: %SOURCE%\NamasteBuddha.exe
    pause
    exit /b 1
)
mkdir "%DEST%" 2>nul
xcopy "%SOURCE%\*" "%DEST%\" /E /I /Y
powershell -NoProfile -Command "$WS=New-Object -ComObject WScript.Shell;$SC=$WS.CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Namaste Buddha.lnk');$SC.TargetPath='C:\Namaste Buddha\NamasteBuddha\NamasteBuddha.exe';$SC.WorkingDirectory='C:\Namaste Buddha\NamasteBuddha';$SC.IconLocation='%~dp0namaste.ico';$SC.Save();Write-Host 'Shortcut created'"
echo Installed to %DEST%
echo Starting Namaste Buddha...
start "" "%DEST%\NamasteBuddha.exe"
pause
