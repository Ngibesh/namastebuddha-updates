import os
import subprocess
import sys
import zipfile

ROOT = r"D:\NamasteBuddhaERP\android"
SDK = r"D:\taikun\devtools\android-sdk"
JDK = r"D:\taikun\devtools\jdk17\jdk-17.0.20.1+1"
BUILD_TOOLS = os.path.join(SDK, "build-tools", "34.0.0")
ANDROID_JAR = os.path.join(SDK, "platforms", "android-34", "android.jar")
BUILD = os.path.join(ROOT, "build")
CLASSES = os.path.join(BUILD, "classes")
DEX = os.path.join(BUILD, "dex")
OUTPUT = os.path.join(ROOT, "NamasteBuddha.apk")
KEYSTORE = os.path.join(ROOT, "namaste-debug.keystore")


def run(cmd, cwd=None):
    print("+ " + " ".join(cmd))
    result = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    print(result.stdout)
    if result.returncode != 0:
        raise SystemExit(f"Command failed with {result.returncode}: {' '.join(cmd)}")
    return result


def all_classes():
    out = []
    for base, _dirs, files in os.walk(CLASSES):
        for name in files:
            if name.endswith(".class"):
                out.append(os.path.join(base, name))
    return sorted(out)


def ensure_keystore():
    if os.path.exists(KEYSTORE):
        return
    run([
        os.path.join(JDK, "bin", "keytool.exe"),
        "-genkeypair", "-v", "-keystore", KEYSTORE, "-storepass", "android",
        "-keypass", "android", "-alias", "androiddebugkey", "-keyalg", "RSA",
        "-keysize", "2048", "-validity", "10000", "-dname", "CN=Android Debug,O=Android,C=US",
    ])


def main():
    os.makedirs(BUILD, exist_ok=True)
    os.makedirs(CLASSES, exist_ok=True)
    os.makedirs(DEX, exist_ok=True)
    os.makedirs(os.path.join(BUILD, "gen"), exist_ok=True)

    run([os.path.join(BUILD_TOOLS, "aapt2.exe"), "compile", "--dir", os.path.join(ROOT, "res"),
         "-o", os.path.join(BUILD, "res.zip")])
    run([
        os.path.join(BUILD_TOOLS, "aapt2.exe"), "link",
        "-o", os.path.join(BUILD, "app-unsigned.apk"),
        "-I", ANDROID_JAR,
        "--manifest", os.path.join(ROOT, "AndroidManifest.xml"),
        "--java", os.path.join(BUILD, "gen"),
        "--min-sdk-version", "24", "--target-sdk-version", "34",
        os.path.join(BUILD, "res.zip"),
    ])
    run([
        os.path.join(JDK, "bin", "javac.exe"), "-encoding", "UTF-8",
        "-cp", ANDROID_JAR, "-d", CLASSES,
        os.path.join(ROOT, "src", "com", "namastebuddha", "app", "MainActivity.java"),
        os.path.join(BUILD, "gen", "com", "namastebuddha", "app", "R.java"),
    ])
    class_files = all_classes()
    run([
        os.path.join(BUILD_TOOLS, "d8.bat"), "--release", "--min-api", "24",
        "--lib", ANDROID_JAR, "--output", DEX, *class_files,
    ])

    source = os.path.join(BUILD, "app-unsigned.apk")
    with_dex = os.path.join(BUILD, "app-with-dex.apk")
    dex_path = os.path.join(DEX, "classes.dex")
    if not os.path.exists(dex_path):
        raise SystemExit(f"DEX not created: {dex_path}")
    with zipfile.ZipFile(source, "r") as zin, zipfile.ZipFile(with_dex, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename in ("classes.dex", "classes2.dex", "META-INF/MANIFEST.MF"):
                continue
            zout.writestr(item, zin.read(item.filename))
        zout.write(dex_path, "classes.dex")

    aligned = os.path.join(BUILD, "app-aligned.apk")
    run([os.path.join(BUILD_TOOLS, "zipalign.exe"), "-f", "4", with_dex, aligned])
    ensure_keystore()
    run([
        os.path.join(BUILD_TOOLS, "apksigner.bat"), "sign",
        "--ks", KEYSTORE, "--ks-pass", "pass:android", "--key-pass", "pass:android",
        "--ks-key-alias", "androiddebugkey", "--out", OUTPUT, aligned,
    ])
    run([os.path.join(BUILD_TOOLS, "apksigner.bat"), "verify", "--verbose", OUTPUT])
    print("APK built:", OUTPUT, os.path.getsize(OUTPUT), "bytes")


if __name__ == "__main__":
    main()
