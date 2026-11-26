# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build for Namaste Buddha.

Produces dist/NamasteBuddha.exe. The original production binary is preserved
separately in the verified backup directory and is not overwritten.
"""
import os
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

hidden = [
    "server", "server_relay", "cloud_backup", "ledger", "receipts", "invoices", "money", "admission_form",
    "database", "translations", "branding", "onedrive_sync", "onedrive_relay",
    "onedrive_relay_store", "onedrive_relay_transport", "sync_worker", "reliability",
    "lan_discovery", "nepali_calendar",
    "PIL", "PIL.Image", "PIL.ImageTk", "PIL.ImageDraw", "PIL.ImageFont",
    "qrcode", "qrcode.image.pil", "reportlab", "reportlab.pdfgen",
    "reportlab.lib.pagesizes",
    "fastapi", "uvicorn", "starlette", "pydantic", "anyio", "h11", "click",
    "win32print", "win32ui",
    "pypdfium2", "pypdfium2.raw", "pypdfium2_raw", "pypdfium2_cfg",
]
hidden += collect_submodules("pypdfium2")
hidden += collect_submodules("pypdfium2_raw")
hidden += collect_submodules("uvicorn")
hidden += ["uvicorn.logging", "uvicorn.config", "uvicorn.server", "uvicorn.main"]
hidden += collect_submodules("fastapi")
hidden += collect_submodules("starlette")
hidden += collect_submodules("pydantic")
hidden += collect_submodules("anyio")

datas = [
    ("namaste logo.jpeg", "."),
    ("icon/main logo.jpeg", "icon"),
    ("logo.png", "."),
    ("admission form.jpeg", "."),
    ("mobile.html", "."),
    ("namaste.ico", "."),
    ("erp.ico", "."),
    ("printer_config.json", "."),
    ("auto_update.json", "."),
    ("ops/ensure_base.py", "ops"),
    ("ops/start_services.py", "ops"),
    ("ops/start_tunnel.py", "ops"),
    ("ops/ensure_tunnel.py", "ops"),
    ("ops/apply_desktop_update.py", "ops"),
    ("ops/make_update_sheet.py", "ops"),
    ("lang/en.json", "lang"),
    ("lang/np.json", "lang"),
    ("pdfjs/pdf.min.js", "pdfjs"),
    ("pdfjs/pdf.worker.min.js", "pdfjs"),
    ("pdfjs/LICENSE", "pdfjs"),
]
datas += collect_data_files("pypdfium2")
datas += collect_data_files("pypdfium2_raw")
datas += collect_data_files("pypdfium2_cfg")

# PDFium loads its native library from beside pypdfium2_raw/bindings.py.
binaries = []
try:
    import pypdfium2_raw
    _pdfium_dll = os.path.join(os.path.dirname(pypdfium2_raw.__file__), "pdfium.dll")
    if os.path.exists(_pdfium_dll):
        binaries.append((_pdfium_dll, "pypdfium2_raw"))
except Exception:
    pass

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=binaries,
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
