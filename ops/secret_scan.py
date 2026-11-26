"""Count credential-shaped literals in project text files without printing them.

Only counts and relative file paths are emitted. Environment-variable reads and
placeholder names such as CLOUDFLARE_API_TOKEN are not credential values.
"""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    "backups", "dist", "apk", "build_v13_21_work", "build_v13_21_out",
    "build_v13_21_out2", "__pycache__", ".git", "node_modules", "receipts",
    "photos", "invoice", "admission_forms", "published", "qa_tmp", "logs",
    "puppeteer_deploy", "ui_sections", "billing_admission_artifacts",
}
TEXT_EXTENSIONS = {
    ".py", ".html", ".js", ".md", ".json", ".ps1", ".spec", ".txt",
    ".xml", ".java", ".gradle", ".properties", ".cfg", ".ini", ".yml", ".yaml",
}
PATTERNS = {
    "cloudflare_token": re.compile(r"(?i)\b(?:cft_|cf_)[A-Za-z0-9_-]{24,}\b"),
    "cloudflare_cfat": re.compile(r"(?i)\bcfat_[A-Za-z0-9_-]{24,}\b"),
    "aws_access_key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "github_token": re.compile(r"\b(?:ghp_|gho_|ghu_|ghs_|ghr_|github_pat_)[A-Za-z0-9_]{20,}\b"),
    "openai_key": re.compile(r"\bsk-[A-Za-z0-9_-]{24,}\b"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "assigned_secret": re.compile(
        r"(?i)\b(?:api[_-]?token|access[_-]?key[_-]?secret|secret[_-]?access[_-]?key|"
        r"r2[_-]?secret|cf[_-]?token|cloudflare[_-]?token)\b\s*[:=]\s*[\"'][^\"']{16,}[\"']"
    ),
    "r2_secret_literal": re.compile(
        r"(?i)\bsecret[_-]?access[_-]?key\b\s*[:=]?\s*[A-Fa-f0-9]{40,}"
    ),
    "access_key_id_literal": re.compile(
        r"(?i)\baccess[_-]?key[_-]?id\b\s*[:=]?\s*[A-Fa-f0-9]{32}\b"
    ),
}


def main():
    counts = {name: 0 for name in PATTERNS}
    files = 0
    hits = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(ROOT).parts
        if any(
            part in SKIP_DIRS or part.startswith(("dist_", "build_", ".lane_", ".offline_"))
            for part in rel_parts[:-1]
        ):
            continue
        if path.suffix.lower() not in TEXT_EXTENSIONS and not path.name.startswith(".env"):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        files += 1
        for name, pattern in PATTERNS.items():
            found = len(pattern.findall(text))
            if found:
                counts[name] += found
                hits.append((name, str(path.relative_to(ROOT)).replace("\\", "/")))
    print("SCANNED_FILES=" + str(files))
    for name, count in counts.items():
        print(f"{name.upper()}={count}")
    for name, relpath in hits:
        print(f"HIT {name} {relpath}")
    print("SECRET_PREFIX_HITS=" + str(sum(counts.values())))


if __name__ == "__main__":
    main()
