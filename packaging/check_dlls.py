"""Every library the built app names must be shipped with it or belong to Windows itself.

    python packaging/check_dlls.py dist/Panchasutra

24 December 2026: the installer had never carried Microsoft's C++ runtime. Every test computer already had it, so nothing
failed; on a new PC the app would not have started."""
import sys
from pathlib import Path

import pefile

# parts of every Windows 10 and 11; anything else has to be in the folder
WINDOWS = {n + ".dll" for n in (
    "advapi32 bcrypt bcryptprimitives comctl32 comdlg32 crypt32 d2d1 d3d11 d3d9 dbghelp dcomp dwmapi dwrite dxgi gdi32 gdi32full "
    "imm32 iphlpapi kernel32 kernelbase msimg32 mswsock ncrypt netapi32 ntdll ole32 oleacc oleaut32 opengl32 powrprof propsys "
    "psapi rpcrt4 rstrtmgr secur32 setupapi shcore shell32 shlwapi synchronization ucrtbase user32 userenv usp10 uxtheme version "
    "mpr winhttp wininet winmm ws2_32 wtsapi32 runtimeobject coremessaging msvcrt d3dcompiler_47 uiautomationcore").split()} | {"winspool.drv"}


def missing(folder):
    folder = Path(folder)
    have = {p.name.lower() for p in folder.glob("*.dll")}
    out = {}
    for f in [*folder.glob("*.exe"), *folder.glob("*.dll")]:
        pe = pefile.PE(str(f), fast_load=True)
        pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
        for i in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
            n = i.dll.decode().lower()
            if n not in have and n not in WINDOWS and not n.startswith(("api-ms-win-", "ext-ms-")):
                out.setdefault(n, []).append(f.name)
        pe.close()
    return out


if __name__ == "__main__":
    bad = missing(sys.argv[1])
    for n, by in sorted(bad.items()):
        print(f"not shipped and not part of Windows: {n} (needed by {', '.join(by)})")
    sys.exit(1 if bad else 0)
