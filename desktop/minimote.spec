# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
BACKEND_DIR = ROOT / "backend"
DESKTOP_DIR = ROOT / "desktop"
FRONTEND_DIST = ROOT / "frontend" / "dist"
BIN_DIR = DESKTOP_DIR / "bin"
ASSETS_DIR = DESKTOP_DIR / "assets"

datas = []
if FRONTEND_DIST.is_dir():
    datas.append((str(FRONTEND_DIST), "frontend/dist"))
if BIN_DIR.is_dir():
    datas.append((str(BIN_DIR), "bin"))
if ASSETS_DIR.is_dir():
    datas.append((str(ASSETS_DIR), "assets"))

hiddenimports = (
    collect_submodules("app")
    + collect_submodules("uvicorn")
    + collect_submodules("sqlalchemy.dialects.sqlite")
    + [
        "fastapi",
        "pydantic",
        "httpx",
        "multipart",
        "python_multipart",
        "dotenv",
        "google.genai",
        "webview",
        "webview.platforms.edgechromium",
        "clr",
        "pythonnet",
        "pystray",
        "pystray._win32",
        "PIL",
        "PIL.Image",
        "PIL.ImageDraw",
        "pyaudiowpatch",
        "numpy",
        "wasapi_capture",
        "startup_registry",
    ]
)

a = Analysis(
    [str(DESKTOP_DIR / "minimote_desktop.py")],
    pathex=[str(BACKEND_DIR), str(DESKTOP_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "scipy", "pandas"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MiniMote",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(ASSETS_DIR / "minimote.ico") if (ASSETS_DIR / "minimote.ico").is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MiniMote",
)
