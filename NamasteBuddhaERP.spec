# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['D:\\hologram monitor\\output\\NamasteBuddhaERP\\main.py'],
    pathex=[],
    binaries=[],
    datas=[('D:\\hologram monitor\\output\\NamasteBuddhaERP\\erp.ico', '.'), ('D:\\hologram monitor\\output\\NamasteBuddhaERP\\database.py', '.'), ('D:\\hologram monitor\\output\\NamasteBuddhaERP\\translations.py', '.'), ('D:\\hologram monitor\\output\\NamasteBuddhaERP\\printer_config.json', '.'), ('D:\\hologram monitor\\output\\NamasteBuddhaERP\\auto_update.json', '.'), ('D:\\hologram monitor\\output\\NamasteBuddhaERP\\logo.png', '.'), ('D:\\hologram monitor\\output\\NamasteBuddhaERP\\logo.jpg', '.'), ('D:\\hologram monitor\\output\\NamasteBuddhaERP\\lang\\en.json', 'lang'), ('D:\\hologram monitor\\output\\NamasteBuddhaERP\\lang\\np.json', 'lang')],
    hiddenimports=['PIL', 'PIL.Image', 'PIL.ImageTk', 'PIL.ImageDraw', 'PIL.ImageFont'],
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
    a.binaries,
    a.datas,
    [],
    name='NamasteBuddhaERP',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['D:\\hologram monitor\\output\\NamasteBuddhaERP\\erp.ico'],
)
