import glob
import os
import re
import shutil
import subprocess
import sys
import zipfile

# Derive every path from this file so the same USB drive works on any laptop.
ROOT = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(ROOT)
ASSETS = os.path.join(ROOT, "assets")


def _first_existing(candidates, label):
    for candidate in candidates:
        if candidate and os.path.isdir(candidate):
            return candidate
    raise SystemExit(
        f"{label} not found. Checked: " + ", ".join(str(c) for c in candidates if c)
    )


def _sdk_path():
    return _first_existing(
        [
            os.path.join(REPO, "apk", "devtools", "android-sdk"),
            os.environ.get("ANDROID_HOME"),
            os.environ.get("ANDROID_SDK_ROOT"),
        ],
        "Android SDK",
    )


def _jdk_path():
    bundled = sorted(
        glob.glob(os.path.join(REPO, "apk", "devtools", "jdk17", "jdk-*")), reverse=True
    )
    return _first_existing(bundled + [os.environ.get("JAVA_HOME")], "JDK 17")


SDK = _sdk_path()
JDK = _jdk_path()
BUILD_TOOLS = os.path.join(SDK, "build-tools", "34.0.0")
ANDROID_JAR = os.path.join(SDK, "platforms", "android-34", "android.jar")
for _required in (BUILD_TOOLS, ANDROID_JAR):
    if not os.path.exists(_required):
        raise SystemExit(f"Required Android build component missing: {_required}")
BUILD = os.path.join(ROOT, "build")
CLASSES = os.path.join(BUILD, "classes")
DEX = os.path.join(BUILD, "dex")
OUTPUT = os.path.join(ROOT, "NamasteBuddha.apk")
KEYSTORE = os.path.join(ROOT, "namaste-debug.keystore")


def run(cmd, cwd=None, echo_output=True):
    print("+ " + " ".join(cmd))
    env = dict(os.environ)
    env["JAVA_HOME"] = JDK
    env["PATH"] = os.path.join(JDK, "bin") + os.pathsep + env.get("PATH", "")
    result = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, env=env)
    if echo_output:
        print(result.stdout)
    if result.returncode != 0:
        if not echo_output:
            print(result.stdout)
        raise SystemExit(f"Command failed with {result.returncode}: {' '.join(cmd)}")
    return result


def production_java_sources():
    sources = []
    for base, _dirs, files in os.walk(os.path.join(ROOT, "src")):
        for name in files:
            # HostTest classes are deterministic JVM checks, not application code.
            if name.endswith(".java") and not name.endswith("HostTest.java"):
                sources.append(os.path.join(base, name))
    return sorted(sources)


def all_classes():
    out = []
    for base, _dirs, files in os.walk(CLASSES):
        for name in files:
            if name.endswith(".class"):
                out.append(os.path.join(base, name))
    return sorted(out)


def expected_class_descriptors(class_files):
    descriptors = set()
    for path in class_files:
        relative = os.path.relpath(path, CLASSES).replace(os.sep, "/")
        descriptors.add("L" + relative[:-6] + ";")
    return descriptors


def verify_dex_coverage(class_files, dex_path, dexdump_path):
    if not os.path.exists(dex_path):
        raise SystemExit(f"DEX not created: {dex_path}")
    if os.path.exists(os.path.join(os.path.dirname(dex_path), "classes2.dex")):
        raise SystemExit("Unexpected classes2.dex: all application classes must fit in classes.dex")
    expected = expected_class_descriptors(class_files)
    if "Lcom/namastebuddha/app/R;" not in expected:
        raise SystemExit("Generated R.class was not compiled")
    output = run([dexdump_path, dex_path], echo_output=False).stdout
    actual = set()
    for line in output.splitlines():
        if "Class descriptor" not in line:
            continue
        match = re.search(r"'(L[^';]+;)'", line)
        if match:
            actual.add(match.group(1))
    missing = sorted(expected - actual)
    if missing:
        raise SystemExit("classes.dex is missing compiled classes: " + ", ".join(missing))
    print(f"DEX coverage verified: {len(expected)} class descriptors")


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
    for generated in (CLASSES, DEX):
        if os.path.isdir(generated):
            shutil.rmtree(generated)
        os.makedirs(generated, exist_ok=True)
    os.makedirs(os.path.join(BUILD, "gen"), exist_ok=True)
    # Bundle the mobile UI so the app opens real, usable screens with saved data
    # when no server answers (offline mode).
    os.makedirs(ASSETS, exist_ok=True)
    shutil.copyfile(os.path.join(os.path.dirname(ROOT), "mobile.html"),
                    os.path.join(ASSETS, "mobile.html"))

    run([os.path.join(BUILD_TOOLS, "aapt2.exe"), "compile", "--dir", os.path.join(ROOT, "res"),
         "-o", os.path.join(BUILD, "res.zip")])
    run([
        os.path.join(BUILD_TOOLS, "aapt2.exe"), "link",
        "-o", os.path.join(BUILD, "app-unsigned.apk"),
        "-I", ANDROID_JAR,
        "--manifest", os.path.join(ROOT, "AndroidManifest.xml"),
        "--java", os.path.join(BUILD, "gen"),
        "-A", ASSETS,
        "--min-sdk-version", "24", "--target-sdk-version", "34",
        os.path.join(BUILD, "res.zip"),
    ])
    java_sources = production_java_sources()
    java_sources.append(os.path.join(BUILD, "gen", "com", "namastebuddha", "app", "R.java"))
    run([
        os.path.join(JDK, "bin", "javac.exe"), "-encoding", "UTF-8",
        "-cp", ANDROID_JAR, "-d", CLASSES,
    ] + sorted(java_sources))
    class_files = all_classes()
    classes_jar = os.path.join(BUILD, "classes.jar")
    run([os.path.join(JDK, "bin", "jar.exe"), "cf", classes_jar, "-C", CLASSES, "."])
    run([
        os.path.join(BUILD_TOOLS, "d8.bat"), "--release", "--min-api", "24",
        "--lib", ANDROID_JAR, "--output", DEX, classes_jar,
    ])

    source = os.path.join(BUILD, "app-unsigned.apk")
    with_dex = os.path.join(BUILD, "app-with-dex.apk")
    dex_path = os.path.join(DEX, "classes.dex")
    verify_dex_coverage(class_files, dex_path, os.path.join(BUILD_TOOLS, "dexdump.exe"))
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
    # Never ship the .idsig sidecar: it is not installable and confuses users.
    for sidecar in (OUTPUT + ".idsig",):
        try:
            if os.path.exists(sidecar):
                os.remove(sidecar)
        except OSError:
            pass
    print("APK built:", OUTPUT, os.path.getsize(OUTPUT), "bytes")


if __name__ == "__main__":
    main()
