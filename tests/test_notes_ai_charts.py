"""Trade notes and the PDF, every chart timeframe, and the AI intraday model (trained and checked on days it never saw)."""
import base64
import struct

import numpy as np
import pandas as pd
import pytest

from lab import charttf as TF
from ps import ai_intraday as AI
from ps import notes as NOTES

from helpers import walk

# a JPEG header with its size (40 x 30): all the PDF writer reads from a page picture
JPEG = (b"\xff\xd8" + b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        + b"\xff\xc0\x00\x11\x08" + struct.pack(">HH", 30, 40) + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01" + b"\xff\xd9")


@pytest.fixture(autouse=True)
def own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(NOTES, "FILE", tmp_path / "notes.json")
    monkeypatch.setattr(NOTES, "export_dir", lambda: tmp_path)
    monkeypatch.setattr(AI, "FILE", tmp_path / "ai.json")
    AI._MODEL.update(m=None, mtime=None)


def test_notes_are_kept_per_stock_and_checked():
    r = NOTES.save({"symbol": "tcs", "text": "Breakout over the base; out if it closes back inside. नमस्ते ₹", "buy": "4100", "target": 4300, "stop": 4020})
    assert r["ok"] and r["warning"] is None
    n = NOTES.get("TCS")
    assert n["text"].endswith("नमस्ते ₹") and (n["buy"], n["target"], n["stop"], n["side"]) == (4100.0, 4300.0, 4020.0, "long")
    w = NOTES.save({"symbol": "TCS", "side": "long", "buy": 100, "target": 90, "stop": 95})
    assert "below the buy price" in w["warning"]
    with pytest.raises(ValueError):
        NOTES.save({"symbol": "TCS", "buy": "abc"})
    with pytest.raises(ValueError):
        NOTES.save({"symbol": "../x"})
    NOTES.save({"symbol": "TCS", "text": ""})
    assert NOTES.get("TCS")["text"] == ""


def test_the_pdf_holds_every_page_and_your_text(tmp_path):
    NOTES.save({"symbol": "TCS", "text": "My reason ₹"})
    page = "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()
    r = NOTES.export_pdf({"symbol": "TCS", "pages": [page, page], "open": False})
    pdf = open(r["path"], "rb").read()
    assert r["ok"] and r["pages"] == 2 and not r["opened"]
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    assert pdf.count(b"/Type /Page ") == 2 and b"/Filter /DCTDecode" in pdf
    assert "My reason ₹".encode("utf-16-be").hex().upper().encode() in pdf            # your text, in any language
    # the cross-reference table points at every object
    xref = int(pdf.rsplit(b"startxref", 1)[1].split()[0])
    assert pdf[xref:xref + 4] == b"xref"
    with pytest.raises(ValueError, match="JPEG or PNG"):
        NOTES.export_pdf({"symbol": "TCS", "pages": ["data:image/gif;base64,AAAA"]})
    with pytest.raises(ValueError, match="nothing"):
        NOTES.export_pdf({"symbol": "TCS", "pages": []})


def test_every_timeframe_from_one_minute_to_one_month():
    assert [v for _, v in TF.labels()] == ["1m", "3m", "5m", "15m", "30m", "1H", "2H", "4H", "D", "W", "M"]
    assert TF.norm("W") == "1wk" and TF.norm("4H") == "4h" and TF.norm("1h") == "60m"
    with pytest.raises(ValueError):
        TF.norm("7m")
    three = TF.resample(walk(375 * 2, intraday=True).tz_convert("UTC"), "3min")
    ist = three.index.tz_convert("Asia/Kolkata")
    assert (ist.minute % 3 == 0).all() and ist[0].strftime("%H:%M") == "09:15"
    hourly = walk(14, intraday=True).tz_convert("UTC")
    hourly.index = pd.DatetimeIndex([pd.Timestamp(f"2026-11-0{2 + i // 7} 09:15", tz="Asia/Kolkata") + pd.Timedelta(hours=i % 7) for i in range(14)]).tz_convert("UTC")
    two = TF.resample(hourly, "120min")
    four = TF.resample(hourly, "240min")
    assert [t.strftime("%H:%M") for t in two.index.tz_convert("Asia/Kolkata")[:4]] == ["09:15", "11:15", "13:15", "15:15"]
    assert [t.strftime("%H:%M") for t in four.index.tz_convert("Asia/Kolkata")[:2]] == ["09:15", "13:15"]
    assert four["high"].iloc[0] == hourly["high"].iloc[:4].max() and four["volume"].iloc[0] == hourly["volume"].iloc[:4].sum()

    def fake_json(url):
        assert "interval=60m" in url and "range=2y" in url
        ts = [int(t.timestamp()) for t in hourly.index]
        q = {k: list(hourly[k]) for k in ("open", "high", "low", "close", "volume")}
        return {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [q]}, "meta": {"regularMarketPrice": 1.0}}]}}
    df, meta = TF.yahoo("TCS.NS", "4H", fake_json)
    assert len(df) == 4 and meta["regularMarketPrice"] == 1.0


def _stock(seed, days=36, edge=0.0):
    """5-minute candles; with an edge, a morning push above the opening range tends to carry on."""
    r = np.random.default_rng(seed)
    rows, p = [], 100.0
    for d in pd.bdate_range("2026-09-01", periods=days):
        drift = 0.0
        for k in range(75):
            t = pd.Timestamp(d).tz_localize("Asia/Kolkata") + pd.Timedelta(minutes=555 + 5 * k)
            if k == 6:
                drift = edge * np.sign(p - rows[-6][4]) if edge else 0.0
            o = p
            p = p * (1 + r.normal(drift, 0.003))
            h, l = max(o, p) * (1 + abs(r.normal(0, .001))), min(o, p) * (1 - abs(r.normal(0, .001)))
            rows.append((t, o, h, l, p, 1000.0 + r.integers(0, 500)))
    return pd.DataFrame(rows, columns=["t", "open", "high", "low", "close", "volume"]).set_index("t")


def test_trades_for_a_day_stop_first_and_square_off():
    mins = np.array([555 + 5 * k for k in range(75)])
    o = np.full(75, 100.0)
    h, l, c = o + 0.2, o - 0.2, o.copy()
    atr = np.full(75, 1 / AI.STOP_ATR)                         # a stop 1 rupee away
    h[10], l[10] = 101.6, 98.9                                 # one candle reaches both: the stop counts first
    R, xi, xp = AI.trades_for_day(o, h, l, c, mins, atr, 1)
    i = 5                                                      # entered at candle 6's open, 100
    assert xi[i] == 10 and xp[i] == pytest.approx(99.0) and R[i] < -1
    assert np.isnan(R[:2]).all()                               # nothing before 09:30
    assert np.isnan(R[mins > 14 * 60 + 30]).all()              # nothing new after 14:30
    quiet = AI.trades_for_day(o, o + .2, o - .2, o, mins, atr, -1)
    last = np.flatnonzero(mins <= 15 * 60 + 10)[-1]
    assert (quiet[1][~np.isnan(quiet[0])] == last).all()       # neither hit: out at the 15:15 close


def test_the_model_is_trained_and_checked_on_days_it_never_saw():
    data = {f"S{i}": _stock(i, edge=0.0015) for i in range(8)}
    out = AI.train(symbols=list(data), loader=lambda s: data[s], log=lambda m: None)
    assert "error" not in out, out
    assert out["stocks"] == 8 and out["days"] == 36 and out["test_from"] > "2026-10-01"
    for side in ("long", "short"):
        t = out["test"][side]
        assert t["picked"] > 0 and t["auc"] is not None
    r = AI.trades_for("S1", df=data["S1"], now=pd.Timestamp("2026-10-20 11:00", tz="Asia/Kolkata"))
    assert r["ai"] and r["model"]["test_from"] == out["test_from"]
    test_from = pd.Timestamp(out["test_from"]).tz_localize("Asia/Kolkata").timestamp()
    assert r["trades"] and all(t["t_in"] >= test_from for t in r["trades"])          # only days it never trained on
    assert all(t["t_out"] >= t["t_in"] for t in r["trades"])                          # a stop can hit on the entry candle
    assert all(t["status"] == "CLOSED" for t in r["trades"][:-1])                     # at 11:00 only the last one can still run
    assert r["state"]["state"] in ("SIGNAL", "NONE") and r["state"]["why"]
    # trades never overlap on one stock
    for a, b in zip(r["trades"], r["trades"][1:]):
        assert b["t_in"] >= a["t_out"]


def test_no_model_yet_starts_training(monkeypatch):
    started = []
    monkeypatch.setattr(AI, "train_in_background", lambda log=print: started.append(1) or True)
    from ps import cpu
    monkeypatch.setattr(cpu, "background_allowed", lambda **k: True)   # outside market hours (in them it waits: test_cpu_policy)
    r = AI.trades_for("TCS", df=_stock(1))
    assert r["training"] and started and "Training the AI intraday model" in r["note"]
