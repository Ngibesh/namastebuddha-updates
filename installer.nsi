!include "MUI2.nsh"
!include "FileFunc.nsh"

Name "Namaste Buddha"
OutFile "Namaste Buddha Setup.exe"
InstallDir "$PROGRAMFILES64\NamasteBuddha"
InstallDirRegKey HKLM "Software\NamasteBuddha" "Install_Dir"
RequestExecutionLevel admin

!define MUI_ABORTWARNING
!define MUI_ICON "namaste.ico"
!define MUI_UNICON "namaste.ico"
!define MUI_WELCOMEPAGE_TITLE "Namaste Buddha Motor Driving Center"
!define MUI_WELCOMEPAGE_TEXT "This wizard will install Namaste Buddha on your computer.$\r$\n$\r$\nA complete management system for driving schools.$\r$\n$\r$\nClick Next to continue."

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
  File "namaste.ico"
  File "namaste logo.jpeg"
  File "admission form.jpeg"
  File "printer_config.json"
  File "auto_update.json"
  File "user_manual.html"
  File "admin_manual.html"
  File "LICENSE.txt"
  File "dist\NamasteBuddha_v13_21\NamasteBuddha.exe"
  SetOutPath "$INSTDIR\lang"
  File "lang\en.json"
  File "lang\np.json"
  SetOutPath "$INSTDIR\backups"
  SetOutPath "$INSTDIR"
  WriteRegStr HKLM "Software\NamasteBuddha" "Install_Dir" "$INSTDIR"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\NamasteBuddha" "DisplayName" "Namaste Buddha"
  WriteRegStr HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\NamasteBuddha" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegDWORD HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\NamasteBuddha" "NoModify" 1
  WriteRegDWORD HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\NamasteBuddha" "NoRepair" 1
  WriteUninstaller "uninstall.exe"
  CreateShortCut "$DESKTOP\Namaste Buddha ERP.lnk" "$INSTDIR\NamasteBuddha.exe" "" "$INSTDIR\namaste.ico"
  CreateDirectory "$SMPROGRAMS\Namaste Buddha"
  CreateShortCut "$SMPROGRAMS\Namaste Buddha\Namaste Buddha ERP.lnk" "$INSTDIR\NamasteBuddha.exe" "" "$INSTDIR\namaste.ico"
  CreateShortCut "$SMPROGRAMS\Namaste Buddha\Uninstall.lnk" "$INSTDIR\uninstall.exe"
  CreateShortCut "$SMPROGRAMS\Namaste Buddha\User Manual.lnk" "$INSTDIR\user_manual.html"
SectionEnd

Section "Uninstall"
  DeleteRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\NamasteBuddha"
  DeleteRegKey HKLM "Software\NamasteBuddha"
  RMDir /r "$INSTDIR"
  Delete "$DESKTOP\Namaste Buddha ERP.lnk"
  RMDir /r "$SMPROGRAMS\Namaste Buddha"
SectionEnd
