# -*- mode: python ; coding: utf-8 -*-
"""Workflow by sera Windows 실행 파일 빌드 설정.

사용법 (프로젝트 폴더에서):
    .\\.venv\\Scripts\\pyinstaller.exe --noconfirm --clean "Workflow by sera.spec"

결과: dist\\Workflow by sera\\Workflow by sera.exe
사용자 데이터는 실행 파일이 아니라 %LOCALAPPDATA%\\Workflow by sera 에 저장된다.
"""
from PyInstaller.utils.hooks import collect_data_files

datas = [
    ("database/schema.sql", "database"),
    ("database/migrations", "database/migrations"),
    ("resources/app.ico", "resources"),
]
datas += collect_data_files("tzdata")

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "pygments", "googleapiclient", "apiclient", "setuptools", "pip"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Workflow by sera",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=["resources/app.ico"],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Workflow by sera",
)
