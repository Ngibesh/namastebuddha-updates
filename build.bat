@echo off
title NAMASTE BUDDHA ERP - BUILD SYSTEM
color 0B
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
echo.
echo  ╔══════════════════════════════════════════════════════════════╗
echo  ║     NAMASTE BUDDHA DRIVING ERP — BUILD SYSTEM v1.0.0       ║
echo  ╚══════════════════════════════════════════════════════════════╝
echo.

REM Step 1: Generate icon
python -c "from PIL import Image, ImageDraw; import os; img=Image.new('RGBA',(256,256),(0,0,0,0)); d=ImageDraw.Draw(img); d.ellipse([0,0,256,256],fill='#0f3460'); d.ellipse([30,30,226,226],fill='#1a5276'); d.ellipse([80,80,176,176],fill='#e94560'); img.save(os.path.join(os.path.dirname(os.path.abspath(__file__)),'erp.ico'),format='ICO',sizes=[(256,256),(64,64),(48,48),(32,32),(16,16)]); print('  [OK] Icon generated')" 2>nul || echo "  [WARN] Icon generation skipped"
if not exist "erp.ico" (
    python -c "import struct; open('erp.ico','wb').write(struct.pack('<HHH',0,1,1)+struct.pack('<BBBBHHIIBBHH',32,32,0,0,1,24,0,0,0,40,0,0)+b'\x00'*3072)"
)

REM Step 2: Seed sample data
echo.
echo  [STEP 2/5] Seeding sample data...
python database.py && python seed_data.py
echo  [OK] Sample data seeded

REM Step 3: Build EXE with PyInstaller
echo.
echo  [STEP 3/5] Building standalone EXE...
if exist "dist\NamasteBuddhaERP.exe" (
    echo  [OK] EXE already exists, skipping build
) else (
    pyinstaller --onefile --windowed --icon=erp.ico --name=NamasteBuddhaERP --add-data "erp.ico;." --add-data "logo.png;." --add-data "logo.jpg;." --add-data "database.py;." --add-data "translations.py;." --add-data "printer_config.json;." --add-data "auto_update.json;." --add-data "lang/en.json;lang" --add-data "lang/np.json;lang" --hidden-import=PIL --hidden-import=win32print --hidden-import=win32ui --hidden-import=PIL.Image --hidden-import=PIL.ImageTk --hidden-import=PIL.ImageDraw --hidden-import=PIL.ImageFont main.py 2>&1
    if exist "dist\NamasteBuddhaERP.exe" (
        echo  [OK] EXE built successfully
    ) else (
        echo  [FAIL] EXE build failed
        echo  The application can still run as Python script: python main.py
    )
)

REM Step 4: Build NSIS installer
echo.
echo  [STEP 4/5] Building installer...
set "NSIS_PATH=C:\Program Files (x86)\NSIS\makensis.exe"
if exist "%NSIS_PATH%" (
    "%NSIS_PATH%" installer.nsi 2>nul
    if exist "NamasteBuddhaERP Setup.exe" (
        echo  [OK] Installer built: NamasteBuddhaERP Setup.exe
    ) else (
        echo  [WARN] Installer build may have failed
    )
) else (
    echo  [WARN] NSIS not found at %NSIS_PATH%
    echo  Manual install: copy dist\NamasteBuddhaERP.exe to target
)

REM Step 5: Create desktop shortcut
echo.
echo  [STEP 5/5] Creating desktop shortcut...
if exist "dist\NamasteBuddhaERP.exe" (
    powershell -Command "$WS=New-Object -ComObject WScript.Shell;$SC=$WS.CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Namaste Buddha Driving ERP.lnk');$SC.TargetPath='%~dp0dist\NamasteBuddhaERP.exe';$SC.WorkingDirectory='%~dp0dist';$SC.IconLocation='%~dp0erp.ico';$SC.Save();Write-Host '  [OK] Desktop shortcut created'"
) else (
    powershell -Command "$WS=New-Object -ComObject WScript.Shell;$SC=$WS.CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Namaste Buddha Driving ERP (Python).lnk');$SC.TargetPath='python';$SC.Arguments='%~dp0main.py';$SC.WorkingDirectory='%~dp0';$SC.IconLocation='%~dp0erp.ico';$SC.Save();Write-Host '  [OK] Desktop shortcut created (Python mode)'"
)

echo.
echo  ╔══════════════════════════════════════════════════════════════╗
echo  ║                    BUILD COMPLETE                          ║
echo  ╚══════════════════════════════════════════════════════════════╝
echo.
if exist "NamasteBuddhaERP Setup.exe" (
    echo  Installer: %~dp0NamasteBuddhaERP Setup.exe
    echo  Launching installer...
    start "" "%~dp0NamasteBuddhaERP Setup.exe"
) else if exist "dist\NamasteBuddhaERP.exe" (
    echo  Standalone EXE: %~dp0dist\NamasteBuddhaERP.exe
) else (
    echo  Python script: %~dp0main.py
)
pause
