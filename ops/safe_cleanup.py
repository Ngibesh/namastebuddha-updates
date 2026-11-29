"""Conservative cleanup of stale, regenerable artifacts.

Only touches F:\\NamasteBuddhaERP and the single approved temp folder
C:\\Users\\hp\\AppData\\Local\\Temp\\opencode. Nothing else on C: is considered.
"""

import os
import re
import shutil
import time
from collections import Counter
from pathlib import Path

WORKSPACE = Path(r"F:\NamasteBuddhaERP").resolve()
APPROVED_TEMP = Path(r"C:\Users\hp\AppData\Local\Temp\opencode").resolve()

EXCLUDED_DIRS = {".m2-repo", ".gradle-home"}
DAY = 24 * 60 * 60
WEEK = 7 * DAY

ROTATED_LOG_RE = re.compile(
    r"(?:\.log\.\d+|\.log\.\d{4}-\d{2}-\d{2}|\.log\.\d{8}"
    r"|\.log\.(?:gz|zip|bz2)|-\d{4}-\d{2}-\d{2}\.log|-\d{8}\.log)$",
    re.IGNORECASE,
)

counts = Counter()
errors = Counter()


def within(path, root):
    """True only for a real (non-symlink) path inside root."""
    if path.is_symlink():
        return False
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def delete_file(path, root, label):
    if not within(path, root) or not path.is_file() or path.is_symlink():
        return
    try:
        path.unlink()
        counts[label] += 1
    except OSError:
        errors[label] += 1


def delete_tree(path, root, label):
    if not within(path, root) or not path.is_dir() or path.is_symlink():
        return
    try:
        shutil.rmtree(path)
        counts[label] += 1
    except OSError:
        errors[label] += 1


def clean_workspace_tree(now):
    """__pycache__, .pytest_cache, and every loose .pyc under the tree."""
    for dirpath, dirnames, filenames in os.walk(WORKSPACE, topdown=True, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            name for name in dirnames
            if name not in EXCLUDED_DIRS and not (current / name).is_symlink()
        ]
        for name in filenames:
            if not name.endswith(".pyc"):
                continue
            path = current / name
            if path.is_symlink():
                continue
            delete_file(path, WORKSPACE, "pyc_files")
        for name in list(dirnames):
            if name not in {"__pycache__", ".pytest_cache"}:
                continue
            target = current / name
            label = "pycache_dirs" if name == "__pycache__" else "pytest_cache_dirs"
            delete_tree(target, WORKSPACE, label)
            dirnames.remove(name)


def clean_directory_contents(directory, label, root, cutoff=None):
    """Delete files/dirs directly inside directory, optionally only if stale."""
    if not directory.is_dir() or directory.is_symlink() or not within(directory, root):
        return
    for entry in directory.iterdir():
        if entry.is_symlink():
            continue
        if cutoff is not None:
            try:
                if entry.stat().st_mtime >= cutoff:
                    continue
            except OSError:
                errors[label] += 1
                continue
        if entry.is_dir():
            delete_tree(entry, root, label + "_dirs")
        elif entry.is_file():
            delete_file(entry, root, label + "_files")


def clean_rotated_logs(now):
    log_root = WORKSPACE / "ops" / "logs"
    cutoff = now - WEEK
    if not log_root.is_dir() or log_root.is_symlink():
        return
    for dirpath, _, filenames in os.walk(log_root, topdown=True, followlinks=False):
        current = Path(dirpath)
        for name in filenames:
            if not ROTATED_LOG_RE.search(name):
                continue
            path = current / name
            if not within(path, WORKSPACE):
                continue
            try:
                if path.stat().st_mtime >= cutoff:
                    continue
            except OSError:
                errors["rotated_logs"] += 1
                continue
            delete_file(path, WORKSPACE, "rotated_logs")


def clean_approved_temp(now):
    cutoff = now - DAY
    if not APPROVED_TEMP.is_dir() or APPROVED_TEMP.is_symlink():
        return
    for dirpath, dirnames, filenames in os.walk(APPROVED_TEMP, topdown=True, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            name for name in dirnames if not (current / name).is_symlink()
        ]
        for name in filenames:
            path = current / name
            if path.is_symlink():
                continue
            try:
                if path.stat().st_mtime >= cutoff:
                    continue
            except OSError:
                errors["approved_temp_files"] += 1
                continue
            delete_file(path, APPROVED_TEMP, "approved_temp_files")


def main():
    now = time.time()
    clean_workspace_tree(now)
    clean_directory_contents(WORKSPACE / ".tmp", "tmp_stale", WORKSPACE, now - DAY)
    clean_directory_contents(
        WORKSPACE / "ops" / "qa_tmp" / "chrome-cache-live",
        "chrome_cache",
        WORKSPACE,
    )
    clean_rotated_logs(now)
    clean_approved_temp(now)

    print("Cleanup counts:")
    for key in sorted(counts):
        print(f"  {key}: {counts[key]}")
    if not counts:
        print("  nothing to delete")
    if errors:
        print("Skipped (errors):")
        for key in sorted(errors):
            print(f"  {key}: {errors[key]}")


if __name__ == "__main__":
    main()
