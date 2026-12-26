# -*- mode: python ; coding: utf-8 -*-
# VidTrans single-file PyInstaller spec (Windows / Linux / macOS compatible).
# Usage (from the project directory):
#   py -m PyInstaller --noconfirm --clean VidTrans.spec
# All offline models/assets (Whisper base.pt, Argos en_ar package, ffmpeg,
# ffprobe, icon) are embedded so the result runs on a clean machine offline.

import os
from PyInstaller.utils.hooks import collect_all

PROJECT_DIR = os.path.abspath(SPECPATH) if 'SPECPATH' in globals() else os.getcwd()
if not os.path.isdir(PROJECT_DIR):
    PROJECT_DIR = os.getcwd()

IS_WIN = os.name == 'nt'

datas = [
    (os.path.join(PROJECT_DIR, 'icon.ico'), '.'),
    (os.path.join(PROJECT_DIR, 'argos_packages'), 'argos_packages'),
]
binaries = []
if IS_WIN:
    datas.append((os.path.join(PROJECT_DIR, 'base.pt'), '.'))
    binaries += [
        (os.path.join(PROJECT_DIR, 'ffmpeg.exe'), '.'),
    ]
    # ffprobe is optional: vidtrans_core.probe_media falls back to parsing
    # ffmpeg's banner when ffprobe is not bundled (saves ~230 MB).
    if os.path.exists(os.path.join(PROJECT_DIR, 'ffprobe.exe')):
        pass
else:
    datas.append((os.path.join(PROJECT_DIR, 'base.pt'), '.'))
    for tool in ('ffmpeg',):
        p = os.path.join(PROJECT_DIR, tool)
        if os.path.exists(p):
            binaries.append((p, '.'))

hiddenimports = ['vidtrans_core']
for pkg in ['argostranslate', 'whisper', 'minisbd', 'sentencepiece', 'ctranslate2', 'scipy']:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:
        print('Warning collecting %s: %s' % (pkg, e))

hiddenimports += [
    'torch',
    'torch._C',
    'numba',
    'llvmlite',
    'tiktoken',
    'tiktoken_ext',
    'tiktoken_ext.openai_public',
    'PIL._tkinter_finder',
    'numpy',
    'scipy.signal',
    'scipy.ndimage',
    'scipy.special',
    'scipy._lib.array_api_compat',
]

excludes = [
    'matplotlib', 'IPython', 'jupyter', 'pytest', 'yt_dlp', 'pygame', 'pandas',
    'spacy', 'transformers', 'tensorflow', 'keras', 'cv2', 'torchvision',
    'torchaudio', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'flask', 'fastapi',
    'uvicorn', 'starlette', 'pydantic', 'moviepy', 'imageio', 'imageio_ffmpeg',
    'googletrans', 'deep_translator', 'IPython.display', 'notebook', 'jedi',
    'pylint', 'mypy', 'sphinx', 'botocore', 'boto3', 'sqlalchemy',
    'sounddevice', 'pyaudio', 'tkinter.test', 'test',
]

a = Analysis(
    [os.path.join(PROJECT_DIR, 'translateor1.py')],
    pathex=[PROJECT_DIR],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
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
    name='VidTrans',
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
    icon=os.path.join(PROJECT_DIR, 'icon.ico') if os.path.exists(os.path.join(PROJECT_DIR, 'icon.ico')) else None,
)
