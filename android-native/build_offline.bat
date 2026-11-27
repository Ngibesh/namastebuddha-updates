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
call tools\gradle-8.7\bin\gradle.bat :app:assembleDebug --no-daemon --offline --build-cache --stacktrace -Dorg.gradle.vfs.watch=false > F:\NamasteBuddhaERP\ops\native_offline_build.log 2>&1
exit /b %ERRORLEVEL%
