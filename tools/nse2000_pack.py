"""python tools/nse2000_pack.py DATA_FOLDER OUT_FOLDER: pack the NSE daily files a Panchasutra data folder holds into
nse2000-data.pack. Put it beside the setup: the setup copies it in, and NSE cash 2000 works without a download.
The prices are NSE's: the pack is for your own computers, not for publishing."""
import json
import sys
import zipfile
from pathlib import Path


def pack(data, out):
    src = Path(data) / "ps" / "nse2000"
    days = sorted((src / "days").glob("????????.npz"))[-262:]
    if not days:
        raise SystemExit(f"no daily files in {src}")
    to = Path(out) / "nse2000-data.pack"
    with zipfile.ZipFile(to, "w", zipfile.ZIP_STORED) as z:             # the day files are compressed already
        for p in days:
            z.write(p, p.name)
        try:
            off = json.loads((src / "meta.json").read_text(encoding="utf-8")).get("no_file") or []
        except (OSError, ValueError):
            off = []
        z.writestr("no_file.json", json.dumps(off))
    return to, len(days)


if __name__ == "__main__":
    to, n = pack(sys.argv[1], sys.argv[2])
    print(f"{to}: {n} days, {to.stat().st_size / 1e6:.0f} MB")
