# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

root = Path(SPECPATH)
assets = root / "assets"
a = Analysis([str(root / "app.py")], pathex=[str(root)], binaries=[],
             datas=[(str(assets / name), "assets") for name in ("template.xlsx", "cottage.png", "cottage.ico")],
             hiddenimports=[], hookspath=[], runtime_hooks=[], excludes=["numpy", "google", "cryptography"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="KvChecker", console=False,
          icon=str(assets / "cottage.ico"), upx=False)
