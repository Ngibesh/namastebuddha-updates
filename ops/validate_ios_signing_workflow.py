from __future__ import annotations

import pathlib
import plistlib
import re
import sys

try:
    import yaml
except ImportError as exc:
    raise SystemExit("FAIL: PyYAML is required to validate the iOS signing workflow") from exc

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github/workflows/build-ios.yml"
PROJECT = ROOT / "ios-native/NamasteBuddha.xcodeproj/project.pbxproj"
INFO = ROOT / "ios-native/Info.plist"
SCHEME = ROOT / (
    "ios-native/NamasteBuddha.xcodeproj/xcshareddata/xcschemes/NamasteBuddha.xcscheme"
)
DOC = ROOT / "ios-native/CI_SIGNING.md"

EXPECTED_VERSION = "13.41"
EXPECTED_BUILD = "54"
EXPECTED_BUNDLE = "com.namastebuddha.ios"
EXPECTED_XCODE_PREFIX = "16."
REQUIRED_SECRETS = [
    "BUILD_CERTIFICATE_BASE64",
    "P12_PASSWORD",
    "BUILD_PROVISION_PROFILE_BASE64",
    "DEVELOPMENT_TEAM",
    "IOS_PROFILE_NAME",
]

# Static red flags: placeholders, disabled/no-op steps, suppressed failures,
# secret interpolation into shell output, or shell tracing that would leak values.
FORBIDDEN_PATTERNS = [
    (r"\bTODO\b", "TODO marker"),
    (r"\bFIXME\b", "FIXME marker"),
    (r"\bplaceholder\b", "placeholder text"),
    (r"\bXXX\b", "XXX marker"),
    (r"\bpass\b", "no-op pass"),
    (r"exit\s+0\b", "hardcoded successful exit"),
    (r"\|\|\s*true\b", "|| true pass-through"),
    (r"continue-on-error\s*:\s*true", "continue-on-error pass-through"),
    (r"set\s+\+e\b", "set +e error suppression"),
    (r"\bif\s*:\s*false\b", "disabled step"),
    (r"\bset\s+-x\b|\bbash\s+-x\b|\bsh\s+-x\b", "shell tracing"),
    (r"echo[^\n]*\$\{\{\s*secrets\.", "secret value echoed from expression"),
    (
        r"echo[^\n]*\$(P12_PASSWORD|BUILD_CERTIFICATE_BASE64|"
        r"BUILD_PROVISION_PROFILE_BASE64|DEVELOPMENT_TEAM|IOS_PROFILE_NAME)\b",
        "secret value echoed from shell variable",
    ),
    (
        r"print\([^\n]*(P12_PASSWORD|BUILD_CERTIFICATE_BASE64|"
        r"BUILD_PROVISION_PROFILE_BASE64|DEVELOPMENT_TEAM|IOS_PROFILE_NAME)",
        "secret value printed from Python",
    ),
]


def main() -> int:
    results: list[tuple[str, bool]] = []

    def check(name: str, ok: bool) -> None:
        results.append((name, bool(ok)))

    if not WORKFLOW.is_file():
        print("FAIL: missing " + WORKFLOW.relative_to(ROOT).as_posix())
        return 1

    raw = WORKFLOW.read_text(encoding="utf-8")
    try:
        config = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        print("FAIL: workflow YAML does not parse: " + str(exc))
        return 1

    check("workflow YAML parses into a mapping", isinstance(config, dict))
    if not isinstance(config, dict):
        _report(results)
        return 1

    trigger = config.get("on", config.get(True))
    check("workflow is manually dispatchable", isinstance(trigger, dict) and "workflow_dispatch" in trigger)
    check("workflow has a push trigger", isinstance(trigger, dict) and "push" in trigger)

    jobs = config.get("jobs", {})
    check("single build job present", list(jobs) == ["build"])
    job = jobs.get("build", {})
    steps = job.get("steps", [])
    check("runs on a macOS runner", str(job.get("runs-on", "")).startswith("macos"))
    check("bash is the default run shell", str(config.get("defaults", {}).get("run", {}).get("shell")) == "bash")

    by_name = {str(step.get("name", "")): step for step in steps}

    def run_body(fragment: str) -> str:
        for name, step in by_name.items():
            if fragment.lower() in name.lower():
                return str(step.get("run", ""))
        return ""

    uses = [str(step.get("uses", "")) for step in steps]
    check("checks out source with actions/checkout", any(value.startswith("actions/checkout@") for value in uses))

    xcode_steps = [
        step for step in steps
        if "setup-xcode@" in str(step.get("uses", ""))
    ]
    xcode_ok = bool(xcode_steps) and str(
        xcode_steps[0].get("with", {}).get("xcode-version", "")
    ).startswith(EXPECTED_XCODE_PREFIX)
    check("sets up Xcode 16.x matching the project format", xcode_ok)

    all_run = "\n".join(str(step.get("run", "")) for step in steps)
    check("runs native source contract verification", "ops/verify_ios_native_contract.py" in all_run)
    check("shows toolchain without tracing secrets", "xcodebuild -version" in all_run)

    workflow_env = config.get("env", {})
    check("pinned bundle id", str(workflow_env.get("IOS_BUNDLE_ID")) == EXPECTED_BUNDLE)
    check("pinned native project path", str(workflow_env.get("IOS_PROJECT")) == "ios-native/NamasteBuddha.xcodeproj")
    check("pinned native scheme", str(workflow_env.get("IOS_SCHEME")) == "NamasteBuddha")

    metadata_body = run_body("Verify native source contract")
    check(
        "release version and build are derived from Info.plist",
        "APP_VERSION=" in metadata_body
        and "APP_BUILD=" in metadata_body
        and "CFBundleShortVersionString" in metadata_body
        and "CFBundleVersion" in metadata_body,
    )
    check(
        "pre-build metadata checks use Info.plist and project.pbxproj",
        "ios-native/Info.plist" in metadata_body
        and "project.pbxproj" in metadata_body
        and "CFBundleShortVersionString" in metadata_body
        and "CFBundleVersion" in metadata_body,
    )

    check("all five signing secret names are referenced", all(name in raw for name in REQUIRED_SECRETS))

    import_body = run_body("Import Apple distribution certificate")
    check("decodes certificate and profile from secrets", "base64 --decode -o" in import_body and "$P12_PASSWORD" in import_body)
    check("imports certificate into an ephemeral keychain", "security import" in import_body and "create-keychain" in import_body)
    check("installs provisioning profile", "Library/MobileDevice/Provisioning Profiles" in import_body)
    check("reads profile metadata for strict matching", "security cms -D" in import_body)

    options_body = run_body("Generate manual app-store export options")
    check(
        "export options use app-store manual signing",
        "'method': 'app-store'" in options_body
        and "'signingStyle': 'manual'" in options_body
        and "'provisioningProfiles'" in options_body,
    )
    check("profile team/name/bundle id are validated", all(
        token in options_body
        for token in ("TeamIdentifier", "DEVELOPMENT_TEAM", "IOS_PROFILE_NAME", "application-identifier")
    ))

    archive_body = run_body("Archive native SwiftUI app")
    archive_required = [
        "-project ios-native/NamasteBuddha.xcodeproj",
        "-scheme NamasteBuddha",
        "-configuration Release",
        "-sdk iphoneos",
        "-destination 'generic/platform=iOS'",
        "-archivePath",
        "CODE_SIGN_STYLE=Manual",
        "PROVISIONING_PROFILE_SPECIFIER=\"$IOS_PROFILE_NAME\"",
        "MARKETING_VERSION=\"$APP_VERSION\"",
        "CURRENT_PROJECT_VERSION=\"$APP_BUILD\"",
        " archive",
    ]
    check("xcodebuild archive uses native project/scheme and manual signing", all(token in archive_body for token in archive_required))

    export_body = run_body("Export signed IPA")
    export_required = [
        "xcodebuild -exportArchive",
        "-archivePath",
        "-exportOptionsPlist",
        "-exportPath",
        "-name '*.ipa'",
        "artifacts/NamasteBuddha.ipa",
    ]
    check("xcodebuild -exportArchive produces NamasteBuddha.ipa", all(token in export_body for token in export_required))

    verify_body = run_body("Verify exported IPA metadata and signature")
    verify_tokens = [
        "unzip -q",
        "codesign --verify",
        "CFBundleIdentifier",
        "CFBundleShortVersionString",
        "CFBundleVersion",
        "os.environ['IOS_BUNDLE_ID']",
        "os.environ['APP_VERSION']",
        "os.environ['APP_BUILD']",
    ]
    check("exported IPA is signature- and metadata-verified", all(token in verify_body for token in verify_tokens))

    upload_steps = [step for step in steps if str(step.get("uses", "")).startswith("actions/upload-artifact@")]
    upload_ok = bool(upload_steps) and str(upload_steps[0].get("with", {}).get("path")) == "artifacts/NamasteBuddha.ipa"
    upload_ok = upload_ok and str(upload_steps[0].get("with", {}).get("if-no-files-found")) == "error"
    check("uploads IPA artifact and fails when missing", upload_ok)

    cleanup_body = run_body("Remove temporary signing material")
    check("cleans signing material without pass-throughs", "delete-keychain" in cleanup_body and "rm -f" in cleanup_body)

    hits: list[str] = []
    for pattern, label in FORBIDDEN_PATTERNS:
        if re.search(pattern, raw, re.IGNORECASE if label in ("TODO marker",) else 0):
            hits.append(label)
    check("no placeholder/TODO/pass-through patterns in workflow", not hits)

    project_text = PROJECT.read_text(encoding="utf-8") if PROJECT.is_file() else ""
    target_match = re.search(r"([0-9A-F]{24}) /\* NamasteBuddha \*/ = \{isa = PBXNativeTarget;", project_text)
    scheme_text = SCHEME.read_text(encoding="utf-8") if SCHEME.is_file() else ""
    scheme_ok = bool(target_match) and target_match.group(1) in scheme_text and "NamasteBuddha.app" in scheme_text
    check("shared Xcode scheme references the native target", scheme_ok)

    info = plistlib.loads(INFO.read_bytes()) if INFO.is_file() else {}
    check(
        "Info.plist is version 13.41 build 54",
        str(info.get("CFBundleShortVersionString")) == EXPECTED_VERSION
        and str(info.get("CFBundleVersion")) == EXPECTED_BUILD,
    )
    check(
        "project.pbxproj matches pinned metadata",
        f"MARKETING_VERSION = {EXPECTED_VERSION};" in project_text
        and f"CURRENT_PROJECT_VERSION = {EXPECTED_BUILD};" in project_text
        and f"PRODUCT_BUNDLE_IDENTIFIER = {EXPECTED_BUNDLE};" in project_text,
    )

    doc_text = DOC.read_text(encoding="utf-8") if DOC.is_file() else ""
    check("CI_SIGNING.md lists every required secret", all(name in doc_text for name in REQUIRED_SECRETS))
    check("CI_SIGNING.md states Windows cannot produce an IPA", "Windows" in doc_text and "cannot" in doc_text)

    if hits:
        print("FORBIDDEN HITS: " + ", ".join(hits))
    _report(results)
    return 1 if any(not ok for _, ok in results) else 0


def _report(results: list[tuple[str, bool]]) -> None:
    for name, ok in results:
        print(("PASS" if ok else "FAIL") + ": " + name)
    failures = sum(1 for _, ok in results if not ok)
    if failures:
        print(f"VALIDATION FAILED ({failures} check(s))")
    else:
        print("VALIDATION OK")


if __name__ == "__main__":
    sys.exit(main())
