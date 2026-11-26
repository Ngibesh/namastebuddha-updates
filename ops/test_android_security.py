"""Windows-runnable source/policy checks for the Android security fixes.

Run from the repository root:
    python ops/test_android_security.py

The test compiles the real Java sources and runs pure JCE/origin helper tests
when the repository's existing JDK/SDK are available. It never builds/signs an
APK and never reads or changes keys, databases, mobile.html, or server code.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
ANDROID = ROOT / "android"
APP = ANDROID / "src" / "com" / "namastebuddha" / "app"
MAIN = (APP / "MainActivity.java").read_text(encoding="utf-8-sig")
ALERTS = (APP / "AlertService.java").read_text(encoding="utf-8-sig")
OFFLINE = (APP / "OfflineStore.java").read_text(encoding="utf-8-sig")
MANIFEST = (ANDROID / "AndroidManifest.xml").read_text(encoding="utf-8-sig")
NETWORK = (ANDROID / "res" / "xml" / "network_security_config.xml").read_text(encoding="utf-8-sig")


class AndroidSecuritySourceTests(unittest.TestCase):
    def test_bridge_is_scoped_to_trusted_document_and_nonce(self):
        self.assertNotRegex(MAIN, r"\.addJavascriptInterface\s*\(")
        self.assertNotIn("@JavascriptInterface", MAIN)
        self.assertIn("onJsPrompt", MAIN)
        self.assertIn("NativeSecurity.sameDocument(callerUrl, activePageUrl)", MAIN)
        self.assertIn("api.__namasteRefreshNonce", MAIN)
        self.assertIn("isTrustedPageUrl(callerUrl)", MAIN)
        self.assertIn("bridgeNonce.equals(request.optString", MAIN)
        self.assertIn("Object.defineProperty(window,'NamasteNative'", MAIN)
        self.assertIn("target.origin!==location.origin", MAIN)
        self.assertIn("args[1]=''", MAIN)
        self.assertIn("Unknown bridge method", MAIN)
        self.assertIn("BRIDGE_PREFIX", MAIN)

    def test_camera_and_file_access_require_trusted_origin(self):
        self.assertNotIn("requestCameraPermission()", MAIN)
        self.assertIn("onPermissionRequest", MAIN)
        self.assertIn("isTrustedPageUrl(origin)", MAIN)
        self.assertIn("sameTrustedOrigin(origin, activeOrigin)", MAIN)
        self.assertIn("RESOURCE_VIDEO_CAPTURE", MAIN)
        self.assertIn("NativeSecurity.sameDocument(origin, activePageUrl)", MAIN)
        self.assertIn("if (!isCurrentCallerTrusted())", MAIN)

    def test_navigation_and_bearer_requests_enforce_origins(self):
        self.assertIn("request.isForMainFrame()", MAIN)
        self.assertIn("rejectUntrustedOrigin", MAIN)
        self.assertIn("Sec-Fetch-Dest", MAIN)
        self.assertIn("hasBearer(request.getRequestHeaders())", MAIN)
        self.assertIn("targetOrigin.equals(NativeSecurity.confirmedOrigin(prefs))", MAIN)
        self.assertIn("clearAuthenticationAndAlerts(true)", MAIN)
        self.assertIn("offerServerConfirmation", MAIN)
        self.assertIn("Only the bundled/native confirmation screen", MAIN)
        self.assertIn("if (!request.isForMainFrame())", MAIN)

    def test_tokens_are_keystore_encrypted_verified_and_origin_bound(self):
        self.assertIn("AesGcmCodec.encrypt(token, keyForAlias(AUTH_KEY_ALIAS))", MAIN)
        self.assertIn("AES/GCM/NoPadding", MAIN)
        self.assertIn("GCMParameterSpec", MAIN)
        self.assertIn("KEY_AUTH_ORIGIN", MAIN)
        self.assertIn("tokenBindingMatches", MAIN)
        self.assertIn("Encrypted token verification failed", MAIN)
        self.assertIn("remove(KEY_TOKEN).commit()", MAIN)
        self.assertIn("Legacy token migration deferred", MAIN)
        self.assertIn("Session origin does not match", MAIN)

    def test_logout_clears_native_and_web_state(self):
        start = MAIN.index("private void clearSession()")
        end = MAIN.index("private void webDataCleared()", start)
        logout = MAIN[start:end]
        for needle in (
            "clearAuthenticationAndAlerts(true)",
            "OfflineStore.clearForLogout",
            "webView.clearCache(true)",
            "WebStorage.getInstance().deleteAllData()",
            "CookieManager.getInstance().removeAllCookies",
            "CookieManager.getInstance().flush()",
            "clearHttpAuthUsernamePassword",
        ):
            self.assertIn(needle, logout)
        self.assertIn("deleteCachedUpdates()", logout)
        helper = MAIN[MAIN.index("private void clearAuthenticationAndAlerts"):MAIN.index("private void clearSession()")]
        self.assertIn("stopAlerts()", helper)

    def test_alert_service_has_no_discovery_or_plaintext_token_path(self):
        for needle in ("DISCOVERY_URLS", "discoverPublic", "readDiscovery", "public_url", "KEY_PUBLIC"):
            self.assertNotIn(needle, ALERTS)
        self.assertNotIn("getString(MainActivity.NativeSecurity.KEY_TOKEN", ALERTS)
        self.assertIn("readTokenForOrigin", ALERTS)
        self.assertIn("confirmedOrigin", ALERTS)
        self.assertIn("isAllowedServerBase", ALERTS)
        self.assertIn("setInstanceFollowRedirects(false)", ALERTS)
        self.assertIn("START_NOT_STICKY", ALERTS)
        self.assertIn("stopBackground()", ALERTS)
        self.assertIn("ACTION_STOP", ALERTS)
        self.assertIn("no alternate origin attempted", ALERTS)

    def test_offline_store_migrates_transactionally_and_never_falls_back(self):
        self.assertIn("DB_VERSION = 3", OFFLINE)
        self.assertIn("scope TEXT NOT NULL", OFFLINE)
        self.assertIn("PRIMARY KEY(kind,item_key,scope)", OFFLINE)
        self.assertIn("PUBLIC_SEED_SCOPE", OFFLINE)
        self.assertIn("adoptLegacy", OFFLINE)
        self.assertIn("encrypted INTEGER NOT NULL DEFAULT 0", OFFLINE)
        self.assertIn("OFFLINE_KEY_ALIAS", OFFLINE)
        self.assertIn("AesGcmCodec.encrypt", OFFLINE)
        self.assertIn("Refusing plaintext offline row", OFFLINE)
        self.assertIn("plaintext write refused", OFFLINE)
        self.assertIn("PRAGMA journal_mode=WAL", OFFLINE)
        self.assertIn("SQLiteDatabase.CONFLICT_REPLACE", OFFLINE)
        self.assertIn("db.beginTransaction()", OFFLINE)
        self.assertIn("db.setTransactionSuccessful()", OFFLINE)
        self.assertIn("db.endTransaction()", OFFLINE)
        self.assertIn("wal_checkpoint(TRUNCATE)", OFFLINE)
        self.assertIn("VACUUM", OFFLINE)
        self.assertIn("secureDelete(file.source)", OFFLINE)
        self.assertIn("clearForLogout", OFFLINE)

    def test_server_is_retained_and_process_restart_loop_is_gone(self):
        self.assertEqual(len(re.findall(r"if \(oldServer == null\) restore\.remove\(KEY_SERVER\)", MAIN)), 2)
        self.assertRegex(
            MAIN,
            r"if \(oldServer == null\) restore\.remove\(KEY_SERVER\); else restore\.putString\(KEY_SERVER, oldServer\);",
        )
        self.assertIn("Never erase the configured server", MAIN)
        self.assertIn("Keep the configured server", MAIN)
        for needle in ("killProcess", "System.exit", "installCrashGuard", "clearCrashBudget"):
            self.assertNotIn(needle, MAIN)
        self.assertNotIn("startActivity(new Intent(MainActivity.this, MainActivity.class))", MAIN)
        self.assertIn("no automatic restart", MAIN)
        self.assertIn("Reopen the app", MAIN)
        self.assertIn("Automatic retries are limited to five attempts", MAIN)

    def test_ota_requires_https_hash_size_limit_signer_and_installer(self):
        self.assertIn("MAX_APK_BYTES = 64L * 1024 * 1024", MAIN)
        self.assertIn("isTrustedOtaUrl", MAIN)
        self.assertNotIn("setInstanceFollowRedirects(true)", MAIN)
        self.assertIn("a verified SHA-256 is required", MAIN)
        self.assertIn("declared > MAX_APK_BYTES", MAIN)
        self.assertIn("total > MAX_APK_BYTES", MAIN)
        self.assertIn("APK SHA-256 mismatch", MAIN)
        self.assertIn("verifyInstalledSignerMatches(apk)", MAIN)
        self.assertIn("GET_SIGNING_CERTIFICATES", MAIN)
        self.assertIn("getApkContentsSigners()", MAIN)
        self.assertIn("APK signer does not match the installed app", MAIN)
        self.assertIn("params.setInstallerPackageName(getPackageName())", MAIN)

    def test_manifest_is_hardened_without_changing_app_identity(self):
        root = ET.fromstring(MANIFEST)
        ns = "{http://schemas.android.com/apk/res/android}"
        release = json.loads(
            (ROOT / "ops" / "published" / "update_manifest.json").read_text(encoding="utf-8-sig")
        )
        self.assertEqual(root.get("package"), "com.namastebuddha.app")
        self.assertEqual(root.get(ns + "versionCode"), str(release["version_code"]))
        self.assertEqual(root.get(ns + "versionName"), release["version_name"])
        app = root.find("application")
        self.assertEqual(app.get(ns + "allowBackup"), "false")
        self.assertEqual(app.get(ns + "usesCleartextTraffic"), "false")
        self.assertEqual(app.get(ns + "networkSecurityConfig"), "@xml/network_security_config")
        permissions = {item.get(ns + "name") for item in root.findall("uses-permission")}
        self.assertIn("android.permission.CAMERA", permissions)
        self.assertNotIn("android.permission.WRITE_EXTERNAL_STORAGE", permissions)
        service = next(item for item in app.findall("service") if item.get(ns + "name") == ".AlertService")
        receiver = next(item for item in app.findall("receiver") if item.get(ns + "name") == ".MainActivity$InstallReceiver")
        self.assertEqual(service.get(ns + "exported"), "false")
        self.assertEqual(receiver.get(ns + "exported"), "false")

    def test_network_config_documents_private_http_exception(self):
        root = ET.fromstring(NETWORK)
        base = root.find("base-config")
        self.assertEqual(base.get("cleartextTrafficPermitted"), "true")
        self.assertIsNone(root.find("debug-overrides"))
        anchors = base.find("trust-anchors").findall("certificates")
        self.assertEqual([item.get("src") for item in anchors], ["system"])
        self.assertIn("RFC1918/loopback", NETWORK)
        self.assertIn("reject", NETWORK)
        self.assertIn("public HTTP", NETWORK)

    def test_stop_action_matches_between_activity_and_service(self):
        activity_action = re.search(r'ACTION_STOP_ALERTS\s*=\s*"([^"]+)"', MAIN).group(1)
        service_action = re.search(r'ACTION_STOP\s*=\s*"([^"]+)"', ALERTS).group(1)
        self.assertEqual(activity_action, service_action)


class JavaCompileAndHelperTests(unittest.TestCase):
    def test_zz_compile_sources_and_run_pure_helpers(self):
        jdk = Path(os.environ.get(
            "ANDROID_JDK_HOME",
            str(ROOT / "apk" / "devtools" / "jdk17" / "jdk-17.0.21+9"),
        ))
        sdk = Path(os.environ.get(
            "ANDROID_SDK_HOME",
            str(ROOT / "apk" / "devtools" / "android-sdk"),
        ))
        javac = jdk / "bin" / ("javac.exe" if os.name == "nt" else "javac")
        java = jdk / "bin" / ("java.exe" if os.name == "nt" else "java")
        android_jar = sdk / "platforms" / "android-34" / "android.jar"
        if not javac.exists() or not java.exists() or not android_jar.exists():
            self.skipTest("Existing JDK/SDK not found; set ANDROID_JDK_HOME and ANDROID_SDK_HOME")
        sources = sorted((ANDROID / "src").rglob("*.java"))
        sources.append(ROOT / "ops" / "AndroidSecurityHelpersTest.java")
        with tempfile.TemporaryDirectory(prefix="nb-android-security-") as temporary:
            temp = Path(temporary)
            classes = temp / "classes"
            classes.mkdir()
            generated = temp / "gen" / "com" / "namastebuddha" / "app" / "R.java"
            generated.parent.mkdir(parents=True)
            generated.write_text(
                "package com.namastebuddha.app; public final class R {"
                " public static final class drawable { public static final int ic_launcher=1; } }\n",
                encoding="utf-8",
            )
            sources.append(generated)
            compile_result = subprocess.run(
                [str(javac), "-encoding", "UTF-8", "-cp", str(android_jar), "-d", str(classes)]
                + [str(source) for source in sources],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            self.assertEqual(compile_result.returncode, 0, compile_result.stdout)
            run_result = subprocess.run(
                [str(java), "-cp", str(classes) + os.pathsep + str(android_jar),
                 "com.namastebuddha.app.AndroidSecurityHelpersTest"],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            self.assertEqual(run_result.returncode, 0, run_result.stdout)
            print(run_result.stdout.strip())


if __name__ == "__main__":
    unittest.main(verbosity=2)
