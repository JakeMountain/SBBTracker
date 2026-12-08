# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules
import glob

hidden_battlesim = collect_submodules('sbbbattlesim')
hidden_tracker = [ file[2:].replace("/", ".").replace("\\", ".").replace(".py", "") for file in glob.glob("./sbbtracker/lang/lang_*.py") ]

a = Analysis(['sbbtracker/application.py'],
             pathex=[],
             binaries=[],
             datas=[],
             hiddenimports=hidden_battlesim+hidden_tracker+['matplotlib.backends.backend_qtagg'],
             hookspath=[],
             hooksconfig={},
             runtime_hooks=[],
             excludes=['scipy', 'seaborn'],  # only pulled in through optional imports when installed
             noarchive=False)
a.datas += [('assets/sbbt.ico', 'assets/sbbt.ico', 'DATA')]
pyz = PYZ(a.pure)

exe = EXE(pyz,
          a.scripts,
          [],
          exclude_binaries=True,
          name='SBBTracker',
          debug=False,
          bootloader_ignore_signals=False,
          strip=False,
          upx=True,
          console=False,
          disable_windowed_traceback=False,
          target_arch=None,
          codesign_identity=None,
          entitlements_file=None,
          icon='assets/sbbt.ico',
          # PyInstaller 6 moves the libraries into an _internal folder by default, which would break the
          # sys._MEIPASS/../assets and ../cards lookups (the installer puts bin/, assets/ and cards/ side by side).
          contents_directory='.')
coll = COLLECT(exe,
               a.binaries,
               a.datas,
               strip=False,
               upx=True,
               upx_exclude=[],
               name='SBBTracker')
