# PyInstaller build for the Panchasutra engine (the scanner, live prices and the local data service, no window).
# The Flutter app (flutter_app/) starts it from engine\\panchasutra-engine.exe next to Panchasutra.exe.
# Run from the repository root:
#   pyinstaller packaging/panchasutra.spec --noconfirm
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
hidden = collect_submodules("lab") + collect_submodules("sm") + collect_submodules("sx") + collect_submodules("ps")
hidden += ["app", "desktop"]

a = Analysis(
    [str(ROOT / "engine.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "web"), "web"), (str(ROOT / "ps" / "filters"), "ps/filters"), (str(ROOT / "ps" / "data"), "ps/data"), (str(ROOT / "ps" / "costs.json"), "ps"), (str(ROOT / "LICENSE"), "."), (str(ROOT / "THIRD_PARTY_NOTICES.txt"), "."), (str(ROOT / "PRIVACY.md"), ".")] + ([(str(ROOT / "build_info.json"), ".")] if (ROOT / "build_info.json").exists() else [])
      + ([(str(ROOT / "relay.json"), ".")] if (ROOT / "relay.json").exists() else []),
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "webview", "keyring", "anthropic"],
    runtime_hooks=[str(ROOT / "packaging" / "rthook_threads.py")],     # one maths thread, set before numpy loads
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="panchasutra-engine", console=False,
          icon=None, version=None)
coll = COLLECT(exe, a.binaries, a.datas, name="engine")
