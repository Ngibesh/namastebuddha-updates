@echo off
title Namaste Buddha Uninstaller
setlocal
set "APP=C:\Namaste Buddha\NamasteBuddha"
taskkill /F /IM NamasteBuddha.exe 2>nul
del "%USERPROFILE%\OneDrive\Desktop\Namaste Buddha.lnk" 2>nul
del "%USERPROFILE%\Desktop\Namaste Buddha.lnk" 2>nul
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Sleep -Seconds 1; Remove-Item -Path 'C:\Namaste Buddha\NamasteBuddha' -Recurse -Force -ErrorAction SilentlyContinue; Remove-Item -Path 'C:\Namaste Buddha' -Recurse -Force -ErrorAction SilentlyContinue"
echo Uninstalled app files. Data files were preserved for safety.
echo Database/data folder was not deleted.
pause
