!include "MUI2.nsh"
!include "FileFunc.nsh"

Name "Namaste Buddha Driving ERP"
OutFile "NamasteBuddhaERP Setup.exe"
InstallDir "$PROGRAMFILES64\NamasteBuddhaERP"
InstallDirRegKey HKLM "Software\NamasteBuddhaERP" "Install_Dir"
RequestExecutionLevel admin

!define MUI_ABORTWARNING
!define MUI_ICON "erp.ico"
!define MUI_UNICON "erp.ico"
!define MUI_WELCOMEPAGE_TITLE "Namaste Buddha Motor Driving Center"
!define MUI_WELCOMEPAGE_TEXT "This wizard will install Namaste Buddha Driving ERP v1.0.0 on your computer.$\r$\n$\r$\nA complete enterprise management system for driving schools.$\r$\n$\r$\nClick Next to continue."

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "LICENSE.txt"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH

!insertmacro MUI_LANGUAGE "English"

Section "Install"
  SetOutPath "$INSTDIR"
  File "erp.ico"
  File "logo.png"
  File "logo.jpg"
  File "printer_config.json"
  File "auto_update.json"
  File "user_manual.html"
  File "admin_manual.html"
  File "LICENSE.txt"
  File "dist\NamasteBuddhaERP.exe"
  SetOutPath "$INSTDIR\lang"
  File "lang\en.json"
  File "lang\np.json"
  SetOutPath "$INSTDIR\backups"
  SetOutPath "$INSTDIR"
  WriteRegStr HKLM "Software\NamasteBuddhaERP" "Install_Dir" "$INSTDIR"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\NamasteBuddhaERP" "DisplayName" "Namaste Buddha Driving ERP"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\NamasteBuddhaERP" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegDWORD HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\NamasteBuddhaERP" "NoModify" 1
  WriteRegDWORD HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\NamasteBuddhaERP" "NoRepair" 1
  WriteUninstaller "uninstall.exe"
  CreateShortCut "$DESKTOP\Namaste Buddha Driving ERP.lnk" "$INSTDIR\NamasteBuddhaERP.exe" "" "$INSTDIR\erp.ico"
  CreateDirectory "$SMPROGRAMS\Namaste Buddha Driving ERP"
  CreateShortCut "$SMPROGRAMS\Namaste Buddha Driving ERP\Namaste Buddha Driving ERP.lnk" "$INSTDIR\NamasteBuddhaERP.exe" "" "$INSTDIR\erp.ico"
  CreateShortCut "$SMPROGRAMS\Namaste Buddha Driving ERP\Uninstall.lnk" "$INSTDIR\uninstall.exe"
  CreateShortCut "$SMPROGRAMS\Namaste Buddha Driving ERP\User Manual.lnk" "$INSTDIR\user_manual.html"
SectionEnd

Section "Uninstall"
  DeleteRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\NamasteBuddhaERP"
  DeleteRegKey HKLM "Software\NamasteBuddhaERP"
  RMDir /r "$INSTDIR"
  Delete "$DESKTOP\Namaste Buddha Driving ERP.lnk"
  RMDir /r "$SMPROGRAMS\Namaste Buddha Driving ERP"
SectionEnd
