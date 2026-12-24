# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Screen Translator (--onedir Windows release)."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

block_cipher = None

project_root = Path(SPECPATH)

datas = [
    (str(project_root / "models" / "opus-mt-en-vi-ct2-int8"), "models/opus-mt-en-vi-ct2-int8"),
]
datas += collect_data_files("rapidocr")

hiddenimports = []
hiddenimports += collect_submodules("rapidocr")
hiddenimports += collect_submodules("onnxruntime")
hiddenimports += collect_submodules("ctranslate2")
hiddenimports += collect_submodules("sentencepiece")

binaries = []
binaries += collect_dynamic_libs("sentencepiece")
sp_libs_dir = project_root / ".venv" / "Lib" / "site-packages" / "sentencepiece.libs"
if sp_libs_dir.exists():
    for dll_path in sp_libs_dir.glob("*.dll"):
        binaries.append((str(dll_path), "sentencepiece.libs"))

a = Analysis(
    [str(project_root / "main.py")],
    pathex=[str(project_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pytest", "matplotlib", "scipy"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ScreenTranslator",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ScreenTranslator",
)
