@echo off
setlocal
set "JAVA_HOME=F:\NamasteBuddhaERP\apk\devtools\jdk17\jdk-17.0.21+9"
set "GRADLE_USER_HOME=F:\NamasteBuddhaERP\.gradle-home"
set "ANDROID_HOME=F:\NamasteBuddhaERP\apk\devtools\android-sdk"
set "ANDROID_SDK_ROOT=F:\NamasteBuddhaERP\apk\devtools\android-sdk"
set "ANDROID_USER_HOME=F:\NamasteBuddhaERP\.android-home"
set "TMP=F:\NamasteBuddhaERP\.tmp"
set "TEMP=F:\NamasteBuddhaERP\.tmp"
cd /d F:\NamasteBuddhaERP\android-native
set /a attempt=0
:loop
set /a attempt+=1
echo ===== ATTEMPT %attempt% =====
call tools\gradle-8.7\bin\gradle.bat :app:assembleDebug --no-daemon --offline --build-cache --info --stacktrace -Dorg.gradle.vfs.watch=false
if %ERRORLEVEL% EQU 0 goto success
if %attempt% LSS 8 goto loop
echo FAILED_AFTER_8_ATTEMPTS
exit /b 1
:success
echo SUCCESS_ATTEMPT_%attempt%
exit /b 0
