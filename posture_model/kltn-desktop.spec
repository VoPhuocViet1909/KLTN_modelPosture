# -*- mode: python ; coding: utf-8 -*-
# Nguồn build chính của Desktop App (build_exe.bat chạy file này). Icon: scripts/make_icon.py.
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.hooks import collect_all

datas = [('posture_transformer.onnx', '.'), ('pose_landmarker_full.task', '.'), ('face_landmarker.task', '.'), ('posture_config.json', '.'), ('schemas', 'schemas'), ('ui', 'ui'), ('assets/icon', 'assets/icon')]
binaries = []
hiddenimports = ['plyer.platforms.win.notification', 'keyring.backends.Windows']
binaries += collect_dynamic_libs('onnxruntime')
tmp_ret = collect_all('mediapipe')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['torch', 'tensorflow', 'PyQt5', 'PyQt6'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='kltn-desktop',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/icon/kltn-desktop.ico',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='kltn-desktop',
)
