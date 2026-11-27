@echo off
setlocal
set "JAVA_HOME=F:\NamasteBuddhaERP\apk\devtools\jdk17\jdk-17.0.21+9"
set "GRADLE_USER_HOME=F:\NamasteBuddhaERP\.gradle-home"
set "ANDROID_HOME=F:\NamasteBuddhaERP\apk\devtools\android-sdk"
set "ANDROID_SDK_ROOT=F:\NamasteBuddhaERP\apk\devtools\android-sdk"
set "ANDROID_USER_HOME=F:\NamasteBuddhaERP\.android-home"
set "TMP=F:\NamasteBuddhaERP\.tmp"
set "TEMP=F:\NamasteBuddhaERP\.tmp"
set "LOG=F:\NamasteBuddhaERP\ops\android_native_build3.log"
set "DONE=F:\NamasteBuddhaERP\ops\android_native_done.flag"
cd /d F:\NamasteBuddhaERP\android-native
del /f /q "%DONE%" 2>nul
start "" /B cmd /c "call tools\gradle-8.7\bin\gradle.bat %* > "%LOG%" 2>&1 & echo done > "%DONE%""
:wait
ping -n 2 127.0.0.1 >nul
echo .
if not exist "%DONE%" goto wait
echo ==== GRADLE OUTPUT ====
type "%LOG%"
endlocal
