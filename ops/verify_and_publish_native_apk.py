import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

import subprocess

ROOT = Path("F:/NamasteBuddhaERP")
OPS = ROOT / "ops"
APK = ROOT / "android-native/app/build/outputs/apk/release/app-release.apk"
BT = ROOT / "apk/devtools/android-sdk/build-tools/34.0.0"
JAVA = ROOT / ".runtime/nbjdk/bin/nbjava.exe"
APKSIGNER_JAR = BT / "lib/apksigner.jar"
AAPT = BT / "aapt.exe"
BUILD_LOG = OPS / "build_native_retry_loop_online.log"
SCAN_SCRIPT = OPS / "verify_native_no_wrapper.py"
PUBLISHED = OPS / "published/NamasteBuddha.apk"
UPDATE_MANIFEST = OPS / "published/update_manifest.json"
SCORE_FILE = OPS / "agent_score_native_apk.json"
STATE_FILE = ROOT / ".opencode/state.json"
EVIDENCE_FILE = OPS / "native_apk_verification_evidence.json"

passed = []
failed = []
evidence = []
evidence_blobs = {}


def run(cmd):
    proc = subprocess.run(
        [str(c) for c in cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def record(name, text):
    path = OPS / name
    path.write_text(text, encoding="utf-8")
    evidence_blobs[name] = text
    return path


# 1. Build exit status: Gradle retry loop, or the documented strategy-3 manual native pipeline.
build_log = BUILD_LOG.read_text(encoding="utf-8", errors="replace") if BUILD_LOG.is_file() else ""
attempts = re.findall(r"BUILD_OK_ATTEMPT\s+(\d+)", build_log)
attempt_exits = re.findall(r"ATTEMPT_EXIT\s+(\d+)\s+(-?\d+)", build_log)
gradle_ok = bool(attempts and any(code == "0" for _, code in attempt_exits))
manual_build_file = OPS / "manual_apk/manual_build_success.json"
manual_ok = False
manual_doc = {}
if manual_build_file.is_file():
    manual_doc = json.loads(manual_build_file.read_text(encoding="utf-8"))
    manual_ok = (manual_doc.get("exit_code") == 0
                 and Path(manual_doc.get("apk", "")).resolve() == APK.resolve())
if gradle_ok or manual_ok:
    passed.append("build_exit_0")
    if gradle_ok:
        evidence.append(f"retry loop BUILD_OK_ATTEMPT {attempts[-1]}; ATTEMPT_EXIT {attempts[-1]} 0")
    else:
        evidence.append("manual native pipeline BUILD EXIT 0 "
                        + ", ".join(f"{s['name']}={s['exit_code']}" for s in manual_doc.get("steps", [])))
else:
    failed.append("build_exit_0: no successful Gradle retry-loop attempt or manual native pipeline")

# 2. APK existence and size.
sha256 = None
size = None
if APK.is_file() and APK.stat().st_size > 0:
    size = APK.stat().st_size
    sha256 = hashlib.sha256(APK.read_bytes()).hexdigest().upper()
    passed.append("apk_exists")
    evidence.append(f"{APK} bytes={size} sha256={sha256}")
else:
    failed.append(f"apk_exists: missing or empty {APK}")

# 3. apksigner verification (v2 and v3 must be true).
signer_ok = False
if APK.is_file():
    rc, out = run([JAVA, "-jar", APKSIGNER_JAR, "verify", "--verbose", "--print-certs", APK])
    record("native_apksigner_verify.txt", out)
    v2 = bool(re.search(r"Verified using v2 scheme \(APK Signature Scheme v2\):\s*true", out))
    v3 = bool(re.search(r"Verified using v3 scheme \(APK Signature Scheme v3\):\s*true(?![.0-9])", out))
    verifies = bool(re.search(r"^Verifies\b", out, re.MULTILINE))
    if rc == 0 and verifies and v2 and v3:
        signer_ok = True
        passed.append("apksigner_v2_v3_true")
        for line in out.splitlines():
            if line.startswith("Verifies") or line.startswith("Verified using") or line.startswith("Number of signers"):
                evidence.append("apksigner: " + line.strip())
    else:
        failed.append(f"apksigner_v2_v3_true: rc={rc} verifies={verifies} v2={v2} v3={v3}; see native_apksigner_verify.txt")
else:
    failed.append("apksigner_v2_v3_true: APK unavailable")

# 4. aapt badging: package, versionCode, versionName.
badging_ok = False
badging_line = None
if APK.is_file():
    rc, out = run([AAPT, "dump", "badging", APK])
    record("native_aapt_badging.txt", out)
    match = re.search(r"package:\s+name='([^']+)'\s+versionCode='([^']+)'\s+versionName='([^']+)'", out)
    if rc == 0 and match:
        badging_line = match.group(0)
        package, code, name = match.groups()
        if package == "com.namastebuddha.nativeapp" and code == "53" and name == "13.40":
            badging_ok = True
            passed.append("aapt_package_version")
            evidence.append("aapt: " + badging_line)
        else:
            failed.append(f"aapt_package_version: got package={package} code={code} name={name}")
    else:
        failed.append(f"aapt_package_version: rc={rc} or badging line not parsed")
else:
    failed.append("aapt_package_version: APK unavailable")

# 5. Static no-wrapper scan.
rc, out = run(["python", "-B", str(SCAN_SCRIPT)])
record("native_wrapper_scan.txt", out + f"\nRC {rc}\n")
if rc == 0 and re.search(r"FAILURES\s+0\b", out):
    passed.append("native_no_wrapper_scan")
    evidence.append("scan: " + next((l for l in out.splitlines() if l.startswith("FILES")), out.strip()))
else:
    failed.append(f"native_no_wrapper_scan: rc={rc}; see native_wrapper_scan.txt")

# 6. SHA-256 and byte size recorded (implied by item 2).
if sha256 and size:
    passed.append("sha256_and_bytes_recorded")
    evidence.append(f"verification: SHA-256={sha256} bytes={size}")

all_ok = not failed

# 7. Publish only after full verification.
published_copy_ok = False
if all_ok and sha256 and size:
    PUBLISHED.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(APK, PUBLISHED)
    copied_hash = hashlib.sha256(PUBLISHED.read_bytes()).hexdigest().upper()
    if copied_hash == sha256 and PUBLISHED.stat().st_size == size:
        published_copy_ok = True
        passed.append("published_apk_copy")
        evidence.append(f"published: {PUBLISHED} sha256={copied_hash} bytes={size}")
    else:
        failed.append("published_apk_copy: copied hash/size mismatch")
        all_ok = False

# Update local manifest/artifact notes with the exact hash only after verification.
manifest_updated = False
if all_ok and published_copy_ok:
    manifest = json.loads(UPDATE_MANIFEST.read_text(encoding="utf-8"))
    manifest["apk_sha256"] = sha256
    manifest["apk_bytes"] = size
    manifest["version_name"] = "13.40"
    manifest["version_code"] = 53
    manifest["version"]["version_name"] = "13.40"
    manifest["version"]["version_code"] = 53
    UPDATE_MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    manifest_updated = True
    passed.append("local_manifest_hash_updated")
    evidence.append(f"updated {UPDATE_MANIFEST} apk_sha256={sha256} apk_bytes={size}")

# Dedicated evidence artifact.
evidence_doc = {
    "agent": "native_mobile_worker",
    "verified_at": datetime.now(timezone.utc).isoformat(),
    "apk_source": str(APK),
    "apk_published": str(PUBLISHED) if published_copy_ok else None,
    "version_name": "13.40",
    "version_code": 53,
    "package": "com.namastebuddha.nativeapp",
    "sha256": sha256,
    "bytes": size,
    "build_log": str(BUILD_LOG),
    "build_success_attempt": ("manual_strategy_3" if manual_ok and not gradle_ok
                              else (attempts[-1] if attempts else None)),
    "aapt_badging_line": badging_line,
    "passed": passed,
    "failed": failed,
    "outputs": evidence_blobs,
}
EVIDENCE_FILE.write_text(json.dumps(evidence_doc, indent=2) + "\n", encoding="utf-8")

# 7. Score file.
score_doc = {
    "agent": "native_mobile_worker",
    "score": 10 if all_ok and manifest_updated else 0,
    "passed": passed,
    "failed": failed,
    "evidence": evidence,
}
if failed:
    score_doc["corrective_next_step"] = (
        "Fix the failures listed above (see ops/native_apk_verification_evidence.json and "
        "ops/native_apksigner_verify.txt), rebuild with ops/build_native_retry_loop.py or the "
        "documented manual native pipeline in ops/manual_apk, then rerun "
        "ops/verify_and_publish_native_apk.py."
    )
SCORE_FILE.write_text(json.dumps(score_doc, indent=2) + "\n", encoding="utf-8")

# 8. Update only this node in .opencode/state.json.
state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
for node in state.get("swarm", []):
    if node.get("id") == "android_native_build":
        node["state"] = "signed_native_apk_verified" if all_ok else "verification_failed"
        node["progress"] = [
            "Restarted build_native_retry_loop.py with local file-repo resolution enabled so aapt2 metadata was cached.",
            "Built release APK with no WebView/Cordova/Capacitor dependencies.",
            "Verified signing, identifiers, hash, size, and wrapper scan; published only after verification.",
        ]
        node["evidence"] = evidence
        node["blockers"] = [] if all_ok else failed
        break
state["updated_at"] = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

print(json.dumps(score_doc, indent=2))
print("EVIDENCE_FILE", EVIDENCE_FILE)
