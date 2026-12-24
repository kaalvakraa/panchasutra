"""Write THIRD_PARTY_NOTICES.txt: every Python and Flutter dependency the app ships, with its licence.

The list is generated, not typed: Python packages come from requirements.txt and everything they pull in (read from the
installed packages' metadata), Flutter packages from flutter_app/pubspec.lock and the LICENSE file each one keeps in the
pub cache. A few hand-written entries cover what no package manager knows about (Market Lab, the FYERS SDK notes, the
Qlib Alpha158 recipe, Wikipedia text). Run it from the repository root before building the installer:

    python packaging/third_party_notices.py            # writes THIRD_PARTY_NOTICES.txt
    python packaging/third_party_notices.py --check    # fails if the file is out of date
"""
import argparse
import os
import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "THIRD_PARTY_NOTICES.txt"

# Works this app uses or credits that no package manager lists.
MANUAL = [
    ("Market Lab", "MIT", "https://github.com/heysanjeevv/market-lab",
     "Panchasutra is built on Market Lab. Copyright (c) 2026 Market Lab contributors. The full MIT licence is in the "
     "LICENSE file next to this one."),
    ("FYERS API v3 Python SDK (read for the wire format; not bundled)", "MIT", "https://github.com/FyersDev/fyers-api-sample-code",
     "The FYERS connector is this app's own code. The SDK's licence is kept in docs/licenses/fyers-apiv3-LICENSE.txt."),
    ("Qlib Alpha158 feature recipe", "MIT", "https://github.com/microsoft/qlib",
     "The AI intraday model's inputs follow the Alpha158 recipe of Microsoft's Qlib project. No Qlib code is included."),
    ("KLineChart 10.1.1", "Apache-2.0", "https://github.com/klinecharts/KLineChart",
     "The stock window's chart. Copyright (c) 2019 lihu. Bundled unchanged in web/vendor, with its LICENSE and NOTICE "
     "files; it includes parts of TradingView's Lightweight Charts, Copyright (c) 2019 TradingView, Inc."),
    ("TradingView Lightweight Charts 4.2.0", "Apache-2.0", "https://www.tradingview.com",
     "Market Lab's own pages draw their charts with it. Copyright (c) 2024 TradingView, Inc. Bundled unchanged in web/vendor, "
     "with its LICENSE file. Charts by TradingView Lightweight Charts(TM), https://www.tradingview.com/."),
    ("Inter, JetBrains Mono and Barlow Condensed (fonts)", "OFL-1.1", "https://openfontlicense.org",
     "The pages' fonts, bundled unchanged in web/vendor/fonts with their licences. Copyright (c) 2016 The Inter Project "
     "Authors, 2020 The JetBrains Mono Project Authors, 2017 The Barlow Project Authors."),
    ("Wikipedia", "CC BY-SA 4.0", "https://en.wikipedia.org/wiki/Wikipedia:Text_of_the_Creative_Commons_Attribution-ShareAlike_4.0_International_License",
     "Research notes show a short company summary fetched from Wikipedia at the time you open them. That text is "
     "Wikipedia's, by its contributors, under CC BY-SA 4.0; the note links to the article it came from."),
    ("MQTT client for IIFL Capital", "(this app's own code)", "https://mqtt.org/",
     "The IIFL live feed uses Panchasutra's own MQTT 3.1.1 client. paho-mqtt is not used or bundled. IIFL's BridgePy "
     "SDK (GPL-3.0) and OpenAlgo (AGPL-3.0) were read to understand the wire format only; none of their code is included."),
    ("Python", "PSF License", "https://docs.python.org/3/license.html",
     "The engine runs on CPython, bundled by PyInstaller."),
    ("Libraries inside Python and the app", "see each", "https://docs.python.org/3/license.html",
     "OpenSSL 3 (Apache-2.0), SQLite (public domain), libffi (MIT), bzip2 (bzip2 licence), XZ Utils liblzma (0BSD), zlib (zlib "
     "licence), Expat (MIT). Their notices are part of Python's licence, printed below."),
    ("Microsoft Visual C++ runtime and WebView2 loader", "Microsoft licence terms", "https://learn.microsoft.com/visualstudio/releases/2022/redistribution",
     "msvcp140.dll, vcruntime140.dll, vcruntime140_1.dll and WebView2Loader.dll, shipped unchanged as Microsoft allows. "
     "Copyright (c) Microsoft Corporation."),
    ("PyInstaller bootloader", "GPL-2.0 with the bootloader exception", "https://pyinstaller.org/en/stable/license.html",
     "The engine's .exe is built with PyInstaller. Its bootloader exception allows shipping the result under any licence."),
    ("Inno Setup", "Inno Setup License", "https://jrsoftware.org/files/is/license.txt", "The installer is built with Inno Setup."),
]

# Python packages that are only used to build or test, never shipped in the engine.
PY_BUILD_ONLY = {"pyinstaller", "pyinstaller-hooks-contrib", "altgraph", "pefile", "pywin32-ctypes", "setuptools",
                 "packaging", "pip", "wheel", "pytest", "pluggy", "iniconfig"}


def _req_names(path):
    out = []
    for line in path.read_text().splitlines():
        line = line.split("#")[0].strip()
        if line:
            out.append(re.split(r"[<>=!~;\[ ]", line)[0].strip())
    return out


def _norm(n):
    return re.sub(r"[-_.]+", "-", n).lower()


def _licence_of(dist):
    m = dist.metadata
    expr = m.get("License-Expression")
    if expr:
        return expr
    lic = (m.get("License") or "").strip()
    if lic.lower() in ("dual license", "unknown", "other/proprietary license"):
        lic = ""
    if lic and len(lic) < 80 and "\n" not in lic:
        return lic
    cls = [c.split("::")[-1].strip() for c in (m.get_all("Classifier") or []) if c.startswith("License ::")]
    if cls:
        return ", ".join(cls)
    if lic:
        return lic.splitlines()[0][:80]
    return "see the package"


def python_deps():
    """(name, version, licence, home page) for requirements.txt and everything they depend on, as installed."""
    todo = [_norm(n) for n in _req_names(ROOT / "requirements.txt")]
    seen, rows = set(), []
    while todo:
        n = todo.pop()
        if n in seen or n in PY_BUILD_ONLY:
            continue
        seen.add(n)
        try:
            d = metadata.distribution(n)
        except metadata.PackageNotFoundError:
            rows.append((n, "not installed here", "see the package", ""))
            continue
        home = d.metadata.get("Home-page") or ""
        for u in d.metadata.get_all("Project-URL") or []:
            if not home and "," in u:
                home = u.split(",", 1)[1].strip()
        rows.append((d.metadata["Name"], d.version, _licence_of(d), home))
        for r in d.requires or []:
            if "extra ==" in r:
                continue
            if ";" in r and "sys_platform" not in r and "platform_system" not in r and "python_version" not in r:
                continue
            todo.append(_norm(re.split(r"[<>=!~;\[ (]", r)[0]))
    return sorted(rows, key=lambda r: r[0].lower())


def _lock_packages(lock):
    """{name: (version, kind)} from pubspec.lock; kind is "direct main", "direct dev" or "transitive"."""
    out, name, ver = {}, None, None
    for line in lock.read_text().splitlines():
        m = re.match(r"^  ([a-z0-9_]+):\s*$", line)
        if m:
            name, ver = m.group(1), None
            continue
        m = re.match(r'^    version: "?([^"]+)"?', line)
        if m and name:
            ver = m.group(1)
        m = re.match(r'^    dependency: "?([^"]+)"?', line)
        if m and name:
            out[name] = [ver, m.group(1)]
        if ver and name in out:
            out[name][0] = ver
    return {k: tuple(v) for k, v in out.items()}


def _deps_in(pubspec):
    """Names under `dependencies:` (not dev_dependencies) in a pubspec.yaml."""
    if not pubspec.exists():
        return None
    out, inside = [], False
    for line in pubspec.read_text(errors="replace").splitlines():
        if re.match(r"^dependencies:\s*$", line):
            inside = True
            continue
        if inside and re.match(r"^\S", line):
            break
        m = re.match(r"^  ([a-z0-9_]+):", line)
        if inside and m:
            out.append(m.group(1))
    return out


# What the Flutter SDK's own packages depend on (Flutter 3.50), used when the SDK isn't on this machine.
SDK_DEPS = {"flutter": ["characters", "collection", "listen", "material_color_utilities", "meta", "vector_math", "sky_engine"],
            "flutter_localizations": ["flutter", "intl", "path"], "flutter_web_plugins": ["flutter"], "sky_engine": []}


def _flutter_root():
    if os.environ.get("FLUTTER_ROOT"):
        return Path(os.environ["FLUTTER_ROOT"])
    import shutil
    f = shutil.which("flutter")
    return Path(f).resolve().parent.parent if f else None


def _package_dir(name, ver):
    if ver.startswith("0.0.0"):
        fr = _flutter_root()
        for d in (fr / "packages" / name, fr / "bin" / "cache" / "pkg" / name) if fr else ():
            if d.exists():
                return d
        return None
    for cache in _pub_caches():
        d = cache / f"{name}-{ver}"
        if d.exists():
            return d
    return None


def shipped_flutter(lock_pkgs):
    """Packages reachable from the app's own (non-dev) dependencies. If a package's pubspec can't be read, its
    transitive packages are all kept, so nothing shipped is ever left out."""
    keep = set()
    todo = [n for n, (_, k) in lock_pkgs.items() if k == "direct main"] + ["flutter"]
    unknown = False
    while todo:
        n = todo.pop()
        if n in keep or n not in lock_pkgs:
            continue
        keep.add(n)
        d = _package_dir(n, lock_pkgs[n][0])
        deps = _deps_in(d / "pubspec.yaml") if d else None
        if deps is None and lock_pkgs[n][0].startswith("0.0.0"):
            deps = SDK_DEPS.get(n)
        if deps is None:
            unknown = True
            continue
        todo += deps
    if unknown:
        keep |= {n for n, (_, k) in lock_pkgs.items() if k == "transitive"}
    return keep


def _pub_caches():
    c = []
    if os.environ.get("PUB_CACHE"):
        c.append(Path(os.environ["PUB_CACHE"]))
    if os.environ.get("LOCALAPPDATA"):
        c.append(Path(os.environ["LOCALAPPDATA"]) / "Pub" / "Cache")
    c.append(Path.home() / ".pub-cache")
    return [p / "hosted" / "pub.dev" for p in c]


def _guess(text):
    t = text.lower()
    if "apache license" in t:
        return "Apache-2.0"
    if "permission is hereby granted, free of charge" in t:
        return "MIT"
    if "redistribution and use in source and binary forms" in t:
        return "BSD-3-Clause" if "neither the name" in t or "names of its" in t else "BSD-2-Clause"
    if "mozilla public license" in t:
        return "MPL-2.0"
    if "gnu lesser general public" in t:
        return "LGPL"
    if "gnu general public" in t:
        return "GPL"
    return "see the licence text"


def flutter_deps():
    """(name, version, licence) for each pub.dev package in pubspec.lock, read from its LICENSE in the pub cache."""
    lock = ROOT / "flutter_app" / "pubspec.lock"
    pkgs = _lock_packages(lock)
    keep = shipped_flutter(pkgs)
    rows = []
    for name, (ver, _) in sorted(pkgs.items()):
        if name not in keep:
            continue
        if ver.startswith("0.0.0"):            # sdk: flutter, flutter_test and the like (BSD-3-Clause, Flutter authors)
            rows.append((name, "Flutter SDK", "BSD-3-Clause"))
            continue
        lic = "see the package on pub.dev"
        for cache in _pub_caches():
            d = cache / f"{name}-{ver}"
            for f in ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE"):
                if (d / f).exists():
                    lic = _guess((d / f).read_text(errors="replace"))
                    break
            else:
                continue
            break
        rows.append((name, ver, lic))
    return rows


def licence_texts():
    """[(what, text)]: the full licence of Python and of each Python package in the engine (PyInstaller leaves them out)."""
    out = []
    for f in (Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE",
              Path(os.__file__).parent / "LICENSE.txt"):
        if f.exists():
            out.append(("Python " + sys.version.split()[0], f.read_text(encoding="utf-8", errors="replace").strip()))
            break
    for name, ver, _, _ in python_deps():
        try:
            files = metadata.distribution(name).files or []
        except metadata.PackageNotFoundError:
            continue
        for f in sorted((f for f in files if re.match(r"(LICEN[CS]E|COPYING|NOTICE)", f.name, re.I)), key=str):
            try:
                t = Path(f.locate()).read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if t and all(t != x for _, x in out):
                out.append((f"{name} {ver}: {f.name}", t))
    return out


def build():
    py, fl = python_deps(), flutter_deps()
    bad = [r for r in py if re.search(r"\bA?GPL", r[2]) and "LGPL" not in r[2]] + \
          [r for r in fl if r[2] == "GPL"]
    lines = ["Panchasutra: third-party notices", "=" * 32, "",
             "Panchasutra is MIT-licensed (see LICENSE). It includes or credits the works below. Python and Flutter",
             "packages are listed by a script (packaging/third_party_notices.py) from what the build actually uses;",
             "the Python packages' licences are printed in full at the end; those of the Flutter packages are in the app",
             "under Settings > About > App licences.", ""]
    lines += ["Credited works", "-" * 14]
    for name, lic, url, note in MANUAL:
        lines += [f"{name}", f"  Licence: {lic}", f"  {url}", f"  {note}", ""]
    lines += ["Python packages in the engine", "-" * 29]
    for name, ver, lic, home in py:
        lines.append(f"{name} {ver}: {lic}" + (f"  ({home})" if home else ""))
    lines += ["", "Flutter packages in the app", "-" * 27]
    for name, ver, lic in fl:
        lines.append(f"{name} {ver}: {lic}")
    lines += ["", "Packages used only to build or test (not shipped)", "-" * 49,
              "PyInstaller, pytest, flutter_test, integration_test and their dependencies.", ""]
    for what, t in licence_texts():
        lines += ["=" * 80, what, "=" * 80, t, ""]
    return "\n".join(lines), bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="fail if THIRD_PARTY_NOTICES.txt is out of date")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    text, bad = build()
    if bad:
        print("Copyleft licence found, check before shipping:", bad, file=sys.stderr)
        return 2
    if a.check:
        have = Path(a.out).read_text() if Path(a.out).exists() else ""
        if have != text:
            print("THIRD_PARTY_NOTICES.txt is out of date: run python packaging/third_party_notices.py", file=sys.stderr)
            return 1
        return 0
    Path(a.out).write_text(text, encoding="utf-8")
    print(f"wrote {a.out}: {text.count(chr(10))} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
