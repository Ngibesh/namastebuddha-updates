@echo off
setlocal
set "JAVA_HOME=F:\NamasteBuddhaERP\apk\devtools\jdk17\jdk-17.0.21+9"
set "GRADLE_USER_HOME=F:\NamasteBuddhaERP\.gradle-home"
set "ANDROID_HOME=F:\NamasteBuddhaERP\apk\devtools\android-sdk"
set "ANDROID_SDK_ROOT=F:\NamasteBuddhaERP\apk\devtools\android-sdk"
set "ANDROID_USER_HOME=F:\NamasteBuddhaERP\.android-home"
set "TMP=F:\NamasteBuddhaERP\.tmp"
set "TEMP=F:\NamasteBuddhaERP\.tmp"
set "LOG=F:\NamasteBuddhaERP\ops\android_native_build_detached.log"
set "DONE=F:\NamasteBuddhaERP\ops\android_native_detached_done.flag"
set "EXIT=F:\NamasteBuddhaERP\ops\android_native_detached_exit.txt"
cd /d F:\NamasteBuddhaERP\android-native
del /f /q "%DONE%" 2>nul
del /f /q "%EXIT%" 2>nul
call tools\gradle-8.7\bin\gradle.bat :app:assembleDebug --no-daemon --stacktrace --no-parallel --build-cache --offline --max-workers=1 -Dorg.gradle.vfs.watch=false > "%LOG%" 2>&1
echo %ERRORLEVEL% > "%EXIT%"
echo done > "%DONE%"
endlocal
