from pathlib import Path

path = Path(r"C:\Users\hp\.android\analytics.settings")
if path.is_file():
    path.unlink()
    print("REMOVED", path)
else:
    print("ABSENT", path)
root = path.parent
if root.is_dir() and not any(root.iterdir()):
    root.rmdir()
    print("REMOVED_EMPTY_DIR", root)
