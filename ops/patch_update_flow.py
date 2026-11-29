from __future__ import annotations

from pathlib import Path

ROOT = Path("F:/NamasteBuddhaERP")
FILES = (ROOT / "mobile.html", ROOT / "android/assets/mobile.html")

REPLACEMENTS = [
    (
        "const PERMANENT_UPDATE_BASE = 'https://namaste-buddha-updates.pages.dev';\n"
        "const PERMANENT_MANIFEST_URL = PERMANENT_UPDATE_BASE + '/update_manifest.json';",
        "const PERMANENT_UPDATE_BASE = 'https://github.com/Ngibesh/namastebuddha-updates/releases/download/v13.40-build53';\n"
        "const PERMANENT_MANIFEST_URL = PERMANENT_UPDATE_BASE + '/update_manifest.json';\n"
        "const PERMANENT_RELEASE_PATH = '/Ngibesh/namastebuddha-updates/releases/download/';",
    ),
    (
        "  const apk = parseHttpUrl(raw.apk_url ?? raw.android_apk);",
        "  const apk = parseHttpUrl(raw.apk_permanent_url ?? raw.apk_url ?? raw.android_apk);",
    ),
    (
        "function showApkBanner(title, sub){",
        "function isPermanentReleaseUrl(raw){\n"
        "  try {\n"
        "    const u = new URL(String(raw));\n"
        "    return u.protocol === 'https:' && u.hostname === 'github.com'\n"
        "      && u.pathname.startsWith(PERMANENT_RELEASE_PATH)\n"
        "      && u.pathname.endsWith('/NamasteBuddha.apk');\n"
        "  } catch (e) { return false; }\n"
        "}\n"
        "function updateDismissedFor(version){\n"
        "  try { return localStorage.getItem('nb_update_dismissed') === ('v' + version); } catch (e) { return false; }\n"
        "}\n"
        "function rememberUpdateDismissal(version){\n"
        "  try { localStorage.setItem('nb_update_dismissed', 'v' + version); } catch (e) {}\n"
        "}\n"
        "function showApkBanner(title, sub){",
    ),
    (
        "  if (!candidate || !native || !(native.updateAppVerified || native.updateApp)) return false;\n"
        "  try {",
        "  if (!candidate || !native || !(native.updateAppVerified || native.updateApp)) return false;\n"
        "  if (isPermanentReleaseUrl(candidate.apk_url)) {\n"
        "    toast('Opening the permanent install link…');\n"
        "    return false;\n"
        "  }\n"
        "  try {",
    ),
    (
        "If it says “App not installed”, uninstall the old Namaste Buddha first — your data stays on the server.",
        "If it says “App not installed”, uninstall the old Namaste Buddha first — your saved data stays on this device and syncs when connected.",
    ),
    (
        "  if (canSelfInstall) {\n"
        "    if (st) st.textContent = 'Update available · ' + label + ' (you have v' + (native.name || have) + ')';\n"
        "    if (btn) { btn.textContent = 'Update app now'; btn.dataset.mode = 'update'; }\n"
        "    showApkBanner('App update ready · ' + label, 'Installs from the update link — tap Update');\n"
        "    if (!autoUpdateStarted && document.body.classList.contains('logged-in')) {\n"
        "      autoUpdateStarted = true;\n"
        "      setTimeout(() => { startApkUpdate(); }, 2500);\n"
        "    }\n"
        "  } else {",
        "  const needsManualInstall = isPermanentReleaseUrl(candidate.apk_url);\n"
        "  if (canSelfInstall && !needsManualInstall) {\n"
        "    if (st) st.textContent = 'Update available · ' + label + ' (you have v' + (native.name || have) + ')';\n"
        "    if (btn) { btn.textContent = 'Update app now'; btn.dataset.mode = 'update'; }\n"
        "    if (!updateDismissedFor(candidate.version_name)) showApkBanner('App update ready · ' + label, 'Installs from the update link — tap Update');\n"
        "    if (!autoUpdateStarted && document.body.classList.contains('logged-in')) {\n"
        "      autoUpdateStarted = true;\n"
        "      setTimeout(() => { startApkUpdate(); }, 2500);\n"
        "    }\n"
        "  } else {",
    ),
    (
        "    if (st) st.textContent = 'Android app ' + label + ' is ready to install from the update link.';\n"
        "    if (btn) { btn.textContent = 'Download APK'; btn.dataset.mode = 'download'; }",
        "    if (st) st.textContent = needsManualInstall\n"
        "      ? 'Update ready · ' + label + ' · tap Download APK'\n"
        "      : 'Android app ' + label + ' is ready to install from the update link.';\n"
        "    if (btn) { btn.textContent = 'Download APK'; btn.dataset.mode = 'download'; }\n"
        "    if (needsManualInstall && !updateDismissedFor(candidate.version_name))\n"
        "      showApkBanner('App update ready · ' + label, 'Tap to open the permanent install link');",
    ),
    (
        "$('#apk-banner-x').addEventListener('click', hideApkBanner);",
        "$('#apk-banner-x').addEventListener('click', () => {\n"
        "  if (updateInfo) rememberUpdateDismissal(updateInfo.version_name);\n"
        "  hideApkBanner();\n"
        "});",
    ),
]

for path in FILES:
    text = path.read_text(encoding="utf-8", errors="replace")
    for old, new in REPLACEMENTS:
        count = text.count(old)
        if count != 1:
            raise SystemExit(f"PATCH_COUNT {path} count={count} needle={old[:80]!r}")
        text = text.replace(old, new, 1)
    path.write_text(text, encoding="utf-8")
    print("PATCHED", path, "bytes", len(text.encode("utf-8")))
