"""The PDF of a chart with your plan, and the plan of one stock as the first versions kept it.

A stock's plan and commentary are its calls now (ps/calls.py): any number of targets, for the end of day and intraday.
get() and save() here still answer in the old words, with the first target of the end-of-day call.

Export PDF: the stock window (web/callpdf.js) draws the report pages itself, in any language your computer can show, and
sends them as pictures; PdfWriter puts them into a PDF file in Documents/Panchasutra. The PDF holds only what you wrote,
its numbers and the chart: nothing is added to your commentary."""
import base64
import io
import os
import re
import struct
import sys
import time
from pathlib import Path

from . import data as D

FILE = D.DIR / "notes.json"
MAX_TEXT = 20000
MAX_PAGES = 12
MAX_PAGE_BYTES = 8 * 1024 * 1024
SYMBOL = re.compile(r"^[A-Z0-9&_\-^.]{1,30}$")


def _clean_symbol(s):
    s = str(s or "").strip().upper()
    if not SYMBOL.match(s):
        raise ValueError("give an NSE symbol, like RELIANCE")
    return s


def get(symbol):
    """A stock's end-of-day call in the words of the first versions (one target): text, side, buy, target, stop."""
    from . import calls as CALLS
    sym = _clean_symbol(symbol)
    c = CALLS.one(sym, "eod") or {}
    tg = c.get("targets") or []
    return {"symbol": sym, "text": c.get("note", ""), "side": "short" if c.get("side") == "sell" else "long", "buy": c.get("entry"),
            "target": tg[0]["price"] if tg else None, "stop": c.get("stop"), "updated": c.get("updated")}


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
    """The first versions' save: it changes the first target of the end-of-day call and leaves the others alone."""
    from . import calls as CALLS
    sym = _clean_symbol(body.get("symbol") or body.get("sym"))
    text = str(body.get("text") or "")
    if len(text) > MAX_TEXT:
        raise ValueError(f"notes can be up to {MAX_TEXT} characters")
    buy, target, stop = _price(body.get("buy"), "Buy"), _price(body.get("target"), "Sell (target)"), _price(body.get("stop"), "Stop loss")
    side = body.get("side") if body.get("side") in ("long", "short") else "long"
    old = CALLS.one(sym, "eod") or {}
    rest = [t if old.get("own_shares") else {"price": t["price"]} for t in (old.get("targets") or [])]
    first = [{**(rest[0] if rest else {}), "price": target}] if target else []
    CALLS.save({**{k: old[k] for k in ("trail", "after_t1", "qty") if k in old}, "symbol": sym, "kind": "eod", "side": side, "entry": buy, "stop": stop,
                "targets": first + rest[1:] if first else [], "note": text, "draft": True})
    problem = None
    if buy and target and stop:
        if side == "long" and not (stop < buy < target):
            problem = "for a long trade the stop loss sits below the buy price and the target above it"
        if side == "short" and not (target < buy < stop):
            problem = "for a short trade the stop loss sits above the sell price and the target below it"
    return {"ok": True, **get(sym), "warning": problem}


# ------------------------------------------------------------------------------------------------ the PDF
def export_dir():
    docs = Path.home() / "Documents"
    base = (docs / "Panchasutra") if docs.exists() else (D.DIR / "exports")
    base.mkdir(parents=True, exist_ok=True)
    return base


def picture(data_url):
    """A page picture from the browser, ready for the PDF: (bytes, width, height, how they are packed)."""
    m = re.fullmatch(r"data:image/(jpeg|png);base64,([A-Za-z0-9+/=\s]+)", data_url if isinstance(data_url, str) else "")
    if not m:
        raise ValueError("each page must be a JPEG or PNG picture")
    try:
        raw = base64.b64decode(m[2], validate=False)
    except ValueError:
        raise ValueError("a page picture could not be read") from None
    if len(raw) > MAX_PAGE_BYTES:
        raise ValueError("a page picture is too large")
    if m[1] == "png":
        return _png(raw)
    if raw[:2] != b"\xff\xd8":
        raise ValueError("a page is not a JPEG picture")
    w, h = _jpeg_size(raw)
    return raw, w, h, b"/Filter /DCTDecode"


def _png(raw):
    """A PNG's own compressed rows go into the PDF as they are: no loss, and nothing to unpack here."""
    if raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        raise ValueError("a page is not a PNG picture")
    w, h, depth, colour, _, _, laced = struct.unpack(">IIBBBBB", raw[16:29])
    if (depth, colour, laced) != (8, 2, 0) or not w or not h:
        raise ValueError("a PNG page must be plain RGB, without see-through parts")
    i, data = 8, []
    while i + 8 <= len(raw):
        n, name = struct.unpack(">I4s", raw[i:i + 8])
        if name == b"IDAT":
            data.append(raw[i + 8:i + 8 + n])
        i += 12 + n
    if not data:
        raise ValueError("a page is not a PNG picture")
    return b"".join(data), w, h, b"/Filter /FlateDecode /DecodeParms << /Predictor 15 /Colors 3 /BitsPerComponent 8 /Columns %d >>" % w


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


class PdfWriter:
    """An A4 PDF of page pictures, written to `f` as the pages come: only one of them is in memory at a time."""
    W, H = 595.28, 841.89

    def __init__(self, f):
        self.f, self.at, self.offs, self.kids = f, 0, {}, []
        self.next = 3                                    # 1 is the catalog and 2 the list of pages: both are written last
        self._put(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")

    def _put(self, b):
        self.f.write(b)
        self.at += len(b)

    def _obj(self, body, i=None):
        if i is None:
            i, self.next = self.next, self.next + 1
        self.offs[i] = self.at
        self._put(b"%d 0 obj\n" % i + body + b"\nendobj\n")
        return i

    def page(self, pic, n):
        """One picture filling a page, its shape kept. n: its place among the pages."""
        raw, w, h, packed = pic
        img = self._obj(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB /BitsPerComponent 8 %s /Length %d >>\nstream\n"
                        % (w, h, packed, len(raw)) + raw + b"\nendstream")
        s = min(self.W / w, self.H / h)
        dw, dh = w * s, h * s
        content = f"q {dw:.2f} 0 0 {dh:.2f} {(self.W - dw) / 2:.2f} {self.H - dh:.2f} cm /Im Do Q".encode()
        cid = self._obj(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        self.kids.append((n, self._obj(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.W} {self.H}] /Resources << /XObject << /Im {img} 0 R >> >> "
                                       f"/Contents {cid} 0 R >>".encode())))

    def finish(self, title="", subject=""):
        self._obj(f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for _, p in sorted(self.kids))}] /Count {len(self.kids)} >>".encode(), 2)
        self._obj(b"<< /Type /Catalog /Pages 2 0 R >>", 1)
        info = self._obj(f"<< /Title {_pdf_text(title)} /Subject {_pdf_text(subject[:2000])} /Producer (Panchasutra) >>".encode())
        xref, n = self.at, self.next
        self._put(f"xref\n0 {n}\n0000000000 65535 f \n".encode() + b"".join(f"{self.offs[i]:010d} 00000 n \n".encode() for i in range(1, n))
                  + f"trailer\n<< /Size {n} /Root 1 0 R /Info {info} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())


def build_pdf(pages, title="", subject=""):
    """PDF bytes: one A4 page per picture, the picture filling the page (its shape kept)."""
    f = io.BytesIO()
    w = PdfWriter(f)
    for k, p in enumerate(pages):
        w.page(p, k)
    w.finish(title, subject)
    return f.getvalue()


def new_path(name, folder=None):
    """A free file name for a PDF made now, in the folder for exports."""
    base, folder = f"{re.sub(r'[^A-Za-z0-9_-]', '_', name)}_{time.strftime('%Y-%m-%d_%H%M', time.localtime())}", folder or export_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path, k = folder / f"{base}.pdf", 1
    while path.exists():
        k += 1
        path = folder / f"{base}_{k}.pdf"
    return path


def show(path):
    """The PDF you asked for, in your PDF reader."""
    if not sys.platform.startswith("win"):
        return False
    try:
        os.startfile(str(path))
        return True
    except Exception:
        return False


def export_pdf(body):
    sym = _clean_symbol(body.get("symbol") or body.get("sym"))
    pages = body.get("pages")
    if not isinstance(pages, list) or not pages:
        raise ValueError("there is nothing to put in the PDF")
    if len(pages) > MAX_PAGES:
        raise ValueError(f"a PDF can have up to {MAX_PAGES} pages")
    pics = [picture(p) for p in pages]
    path = new_path(sym)
    path.write_bytes(build_pdf(pics, title=f"{sym} trade note", subject=get(sym).get("text", "")))
    return {"ok": True, "path": str(path), "pages": len(pics), "opened": show(path) if body.get("open", True) else False}
