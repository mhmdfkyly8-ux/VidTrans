# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, copy_metadata
import os

datas = [
    ('base.pt', '.'),
    ('icon.ico', '.'),
    
]

datas += copy_metadata('imageio')
datas += copy_metadata('imageio-ffmpeg')
datas += copy_metadata('moviepy')

binaries = [
    ('ffmpeg.exe', '.'),
    ('ffprobe.exe', '.'),
]

hiddenimports = []

for pkg in ['argostranslate', 'whisper', 'moviepy', 'imageio_ffmpeg']:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:
        print(f"Warning collecting {pkg}: {e}")


hiddenimports += [
    'torch',
    'torch._C',
    'stanza',
    'moviepy.audio.io.AudioFileClip',
    'moviepy.video.io.VideoFileClip',
    'imageio',
    'imageio_ffmpeg',
    'numba',
    'llvmlite',
    'torch.distributed',
]

a = Analysis(
    ['translateor1.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    
    excludes=[
  'matplotlib', 'IPython', 'jupyter', 'pytest'
    'yt_dlp','pygame','pandas','spacy','transformers','tenserflow',
    'cv2','torch.coda','torchvision',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

splash = Splash(
    'logo.png',
    binaries=a.binaries,
    datas=a.datas,
    text_pos=None,
    text_size=12,
    minify_script=True,
    always_on_top=True,
    max_img_size=(700,800),
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    splash,
    splash.binaries,
    [],
    name='VidTrans',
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
    icon='icon.ico',
)
