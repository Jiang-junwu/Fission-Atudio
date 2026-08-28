# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Fission Studio backend (macOS, Apple Silicon).

与 fission-backend.spec (Windows) 的差异：
- 输出无后缀二进制 fission-backend
- 去掉 Windows 专属参数 (win_no_prefer_redirects / win_private_assemblies)
- 补充 Mac 下 whisper/torch/opencv 常见 hiddenimports
- datas 用绝对路径（spec 文件在仓库根，PyInstaller 在仓库根执行）
"""

import sys

block_cipher = None

datas = [
    ('static', 'static'),
    ('modules', 'modules'),
]

hiddenimports = [
    # uvicorn / fastapi
    'uvicorn',
    'uvicorn.logging',
    'uvicorn.loops',
    'uvicorn.loops.auto',
    'uvicorn.protocols',
    'uvicorn.protocols.http',
    'uvicorn.protocols.http.auto',
    'uvicorn.protocols.websockets',
    'uvicorn.protocols.websockets.auto',
    'uvicorn.protocols.websockets.wsproto_impl',
    'uvicorn.protocols.websockets.websockets_impl',
    'uvicorn.protocols.websockets.auto_impl',
    'uvicorn.lifespan',
    'uvicorn.lifespan.on',
    'fastapi',
    'fastapi.middleware',
    'multipart',
    'multipart.multipart',
    # CV / 图像
    'cv2',
    'PIL',
    'PIL._tkinter_finder',
    # 语音
    'whisper',
    'whisper.audio',
    'whisper.tokenizer',
    'whisper.triton',
    'torch',
    'torch.classes',
    'torchaudio',
    'torchvision',
    # 通用
    'requests',
    'openai',
    'google.generativeai',
    'edge_tts',
    'yt_dlp',
    'ffmpeg',
    # yaml/numpy 等隐式
    'yaml',
    'numpy',
    'numpy.core._multiarray_umath',
]

excludes = [
    'tkinter',
    'matplotlib',
    'scipy',
    'pandas',
    'IPython',
    'notebook',
    'PyQt5',
    'PyQt6',
    'PySide2',
    'PySide6',
]

a = Analysis(
    ['server.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='fission-backend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='fission-backend',
    strip=False,
    upx=False,
)
