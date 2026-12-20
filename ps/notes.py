"""Your trade notes on a stock, and the PDF of the chart with them.

The stock window keeps, for each stock, your own commentary and the prices of your plan: buy, sell (target) and
stop loss. They are saved in your data folder as you type and come back the next time you open that stock.

Export PDF: the stock window draws the report pages itself (the chart with its indicators and your buy, sell and
stop lines, then your prices and your commentary, in any language your computer can show) and sends them here as
pictures; this module puts them into a PDF file in Documents/Panchasutra and opens it. The PDF holds only what
you wrote and the chart: no system text is added to your commentary."""
import base64
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

from sm import market as M

from . import data as D

FILE = D.DIR / "notes.json"
MAX_TEXT = 20000
MAX_PAGES = 12
MAX_PAGE_BYTES = 8 * 1024 * 1024
SYMBOL = re.compile(r"^[A-Z0-9&_\-^.]{1,30}$")
_LOCK = threading.Lock()


def _clean_symbol(s):
    s = str(s or "").strip().upper()
    if not SYMBOL.match(s):
        raise ValueError("give an NSE symbol, like RELIANCE")
    return s


def _load():
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def get(symbol):
    sym = _clean_symbol(symbol)
    n = _load().get(sym) or {}
    return {"symbol": sym, "text": n.get("text", ""), "side": n.get("side", "long"), "buy": n.get("buy"), "target": n.get("target"),
            "stop": n.get("stop"), "updated": n.get("updated")}


def _price(v, what):
    if v in (None, ""):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a price")
    if not 0 < x < 10_000_000:
        raise ValueError(f"{what} must be a positive price")
    return round(x, 2)


def save(body):
    sym = _clean_symbol(body.get("symbol") or body.get("sym"))
    text = str(body.get("text") or "")
    if len(text) > MAX_TEXT:
        raise ValueError(f"notes can be up to {MAX_TEXT} characters")
    side = body.get("side") if body.get("side") in ("long", "short") else "long"
    buy, target, stop = _price(body.get("buy"), "Buy"), _price(body.get("target"), "Sell (target)"), _price(body.get("stop"), "Stop loss")
    problem = None
    if buy and target and stop:
        if side == "long" and not (stop < buy < target):
            problem = "for a long trade the stop loss sits below the buy price and the target above it"
        if side == "short" and not (target < buy < stop):
            problem = "for a short trade the stop loss sits above the sell price and the target below it"
    with _LOCK:
        d = _load()
        if not text.strip() and buy is None and target is None and stop is None:
            d.pop(sym, None)
        else:
            d[sym] = {"text": text, "side": side, "buy": buy, "target": target, "stop": stop, "updated": M.now_ist().isoformat(timespec="seconds")}
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(FILE)
    return {"ok": True, **get(sym), "warning": problem}


# ------------------------------------------------------------------------------------------------ the PDF
def export_dir():
    docs = Path.home() / "Documents"
    base = (docs / "Panchasutra") if docs.exists() else (D.DIR / "exports")
    base.mkdir(parents=True, exist_ok=True)
    return base


def _jpeg(data_url):
    m = re.fullmatch(r"data:image/jpeg;base64,([A-Za-z0-9+/=\s]+)", data_url or "")
    if not m:
        raise ValueError("each page must be a JPEG picture")
    raw = base64.b64decode(m.group(1), validate=False)
    if len(raw) > MAX_PAGE_BYTES:
        raise ValueError("a page picture is too large")
    if raw[:2] != b"\xff\xd8":
        raise ValueError("a page is not a JPEG picture")
    w, h = _jpeg_size(raw)
    return raw, w, h


def _jpeg_size(raw):
    i = 2
    while i + 9 < len(raw):
        if raw[i] != 0xFF:
            i += 1
            continue
        marker = raw[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg = int.from_bytes(raw[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h = int.from_bytes(raw[i + 5:i + 7], "big")
            w = int.from_bytes(raw[i + 7:i + 9], "big")
            if w and h:
                return w, h
        i += 2 + seg
    raise ValueError("could not read the size of a page picture")


def _pdf_text(s):
    """A PDF text string in UTF-16 (so any language survives), as <FEFF...>."""
    return "<FEFF" + str(s).encode("utf-16-be").hex().upper() + ">"


def build_pdf(pages, title="", subject=""):
    """PDF bytes: one A4 page per picture, the picture filling the page (its shape kept)."""
    W, H = 595.28, 841.89
    objs = []

    def add(b):
        objs.append(b)
        return len(objs)
    catalog = add(None)
    pages_id = add(None)
    kids = []
    for k, (raw, w, h) in enumerate(pages):
        img = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n"
                  % (w, h, len(raw)) + raw + b"\nendstream")
        s = min(W / w, H / h)
        dw, dh = w * s, h * s
        x, y = (W - dw) / 2, H - dh
        content = f"q {dw:.2f} 0 0 {dh:.2f} {x:.2f} {y:.2f} cm /Im{k} Do Q".encode()
        cid = add(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        pid = add(f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {W} {H}] /Resources << /XObject << /Im{k} {img} 0 R >> >> /Contents {cid} 0 R >>".encode())
        kids.append(pid)
    objs[catalog - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode()
    objs[pages_id - 1] = f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for p in kids)}] /Count {len(kids)} >>".encode()
    info = add(f"<< /Title {_pdf_text(title)} /Subject {_pdf_text(subject[:2000])} /Producer (Panchasutra) >>".encode())
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offs = []
    for i, b in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + b + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root {catalog} 0 R /Info {info} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def export_pdf(body):
    sym = _clean_symbol(body.get("symbol") or body.get("sym"))
    pages = body.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("there is nothing to put in the PDF")
    if len(pages) > MAX_PAGES:
        raise ValueError(f"a PDF can have up to {MAX_PAGES} pages")
    pics = [_jpeg(p) for p in pages]
    note = get(sym)
    pdf = build_pdf(pics, title=f"{sym} trade note", subject=note.get("text", ""))
    stamp = time.strftime("%Y-%m-%d_%H%M", time.localtime())
    path = export_dir() / f"{re.sub(r'[^A-Z0-9_-]', '_', sym)}_{stamp}.pdf"
    k = 1
    while path.exists():
        k += 1
        path = path.with_name(f"{re.sub(r'[^A-Z0-9_-]', '_', sym)}_{stamp}_{k}.pdf")
    path.write_bytes(pdf)
    opened = False
    if body.get("open", True) and sys.platform.startswith("win"):
        try:
            os.startfile(str(path))          # noqa: the PDF you asked for, in your PDF reader
            opened = True
        except Exception:
            pass
    return {"ok": True, "path": str(path), "pages": len(pics), "opened": opened}
