# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build for Namaste Buddha.

Produces dist/NamasteBuddha.exe. The original production binary is preserved
separately in the verified backup directory and is not overwritten.
"""
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

hidden = [
    "server", "cloud_backup", "ledger", "receipts", "money", "admission_form",
    "database", "translations",
    "PIL", "PIL.Image", "PIL.ImageTk", "PIL.ImageDraw", "PIL.ImageFont",
    "qrcode", "qrcode.image.pil", "reportlab", "reportlab.pdfgen",
    "reportlab.lib.pagesizes",
    "fastapi", "uvicorn", "starlette", "pydantic", "anyio", "h11", "click",
    "win32print", "win32ui",
]
hidden += collect_submodules("uvicorn")
hidden += collect_submodules("fastapi")
hidden += collect_submodules("starlette")
hidden += collect_submodules("pydantic")
hidden += collect_submodules("anyio")

datas = [
    ("namaste logo.jpeg", "."),
    ("admission form.jpeg", "."),
    ("namaste.ico", "."),
    ("erp.ico", "."),
    ("printer_config.json", "."),
    ("auto_update.json", "."),
    ("lang/en.json", "lang"),
    ("lang/np.json", "lang"),
]

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="NamasteBuddha",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=["namaste.ico"],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="NamasteBuddha",
)
