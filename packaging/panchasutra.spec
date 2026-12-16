# PyInstaller build for the Panchasutra desktop app (one folder, windowed). Run from the repository root:
#   pyinstaller packaging/panchasutra.spec --noconfirm
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
hidden = collect_submodules("lab") + collect_submodules("sm") + collect_submodules("sx") + collect_submodules("ps")
hidden += ["keyring.backends.Windows", "webview.platforms.edgechromium", "app"]

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "web"), "web"), (str(ROOT / "ps" / "filters"), "ps/filters"), (str(ROOT / "LICENSE"), ".")],
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Panchasutra", console=False,
          icon=None, version=None)
coll = COLLECT(exe, a.binaries, a.datas, name="Panchasutra")
