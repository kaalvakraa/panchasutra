"""Speed benchmark: how long the app waits for data.

    python -m ps.speedbench --stocks 300            # made-up history: scans, the engine's answers, loading bars
    python -m ps.speedbench --stocks 300 --yahoo 60 # also download 60 real stocks from Yahoo (needs the internet)

It measures, with the same made-up history every time:
- the engine's answers to what the app and the Market Lab pages ask for (time and bytes sent, 20 asks each, from
  one client that keeps its connection open when the engine allows it),
- the intraday and end-of-day scans (first run, when nothing is in memory yet, and the next runs),
- loading every stock's stored bars,
- and with --yahoo, the first-run history download (daily 5 years, hourly 6 months, 5-minute 1 month).
Set PANCHASUTRA_DATA to an empty folder first: it writes made-up bars there.
"""
import argparse
import gzip
import http.client
import json
import os
import statistics
import sys
import threading
import time

import pandas as pd

from lab import bars as B
from sm import market as M

ROUTES = ["/api/ps/status", "/api/ps/progress", "/api/ps/filters", "/api/ps/scan?kind=intraday", "/api/ps/scan?kind=eod",
          "/api/ps/score?kind=eod", "/api/ps/score?kind=combined", "/api/ps/health", "/api/rt/status", "/api/rt/brokers",
          "/", "/smart.html", "/sector.html", "/lab.html", "/panchasutra.html"]
YAHOO = ["RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "HINDUNILVR", "ITC", "SBIN", "BHARTIARTL", "KOTAKBANK",
         "LT", "AXISBANK", "ASIANPAINT", "MARUTI", "SUNPHARMA", "TITAN", "ULTRACEMCO", "BAJFINANCE", "WIPRO", "NESTLEIND",
         "HCLTECH", "TATAMOTORS", "POWERGRID", "NTPC", "ONGC", "JSWSTEEL", "TATASTEEL", "ADANIPORTS", "TECHM", "GRASIM",
         "HINDALCO", "DRREDDY", "CIPLA", "DIVISLAB", "BRITANNIA", "EICHERMOT", "COALINDIA", "BPCL", "HEROMOTOCO", "APOLLOHOSP",
         "BAJAJFINSV", "SHREECEM", "UPL", "INDUSINDBK", "SBILIFE", "HDFCLIFE", "TATACONSUM", "M&M", "DABUR", "PIDILITIND",
         "GODREJCP", "HAVELLS", "SIEMENS", "DLF", "AMBUJACEM", "BERGEPAINT", "COLPAL", "MARICO", "LUPIN", "BIOCON",
         "TORNTPHARM", "MUTHOOTFIN", "BANKBARODA", "PNB", "CANBK", "VEDL", "GAIL", "IOC", "TATAPOWER", "INDIGO"]


class Client:
    """One connection, kept open between asks when the server allows it (as the app's HTTP client does)."""

    def __init__(self, port, token=None):
        self.port, self.conn, self.connects, self.token = port, None, 0, token

    def get(self, path):
        for attempt in range(2):
            if self.conn is None:
                self.conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
                self.connects += 1
            try:
                h = {"Accept-Encoding": "gzip", "Connection": "keep-alive"}
                if self.token:
                    h["X-Panchasutra-Token"] = self.token
                self.conn.request("GET", path, headers=h)
                r = self.conn.getresponse()
                raw = r.read()
                if r.getheader("Connection", "").lower() == "close" or r.version == 10:
                    self.conn.close()
                    self.conn = None
                body = gzip.decompress(raw) if r.getheader("Content-Encoding") == "gzip" else raw
                return r.status, len(raw), body
            except (http.client.HTTPException, OSError):
                self.conn = None
                if attempt:
                    raise


def _ms(xs):
    return round(statistics.median(xs) * 1000, 1)


def bench_routes(port, n=20, token=None):
    out = {}
    c = Client(port, token)
    for path in ROUTES:
        times, sent, size = [], 0, 0
        for i in range(n):
            t = time.perf_counter()
            code, sent, body = c.get(path)
            times.append(time.perf_counter() - t)
            size = len(body)
        out[path] = {"first_ms": round(times[0] * 1000, 1), "median_ms": _ms(times[1:] or times), "bytes_sent": sent,
                     "bytes": size, "code": code}
    out["_connections"] = c.connects
    out["_asks"] = n * len(ROUTES)
    return out


def bench_scans(runs=3):
    from . import scanner as SC
    out = {}
    for kind in ("intraday", "eod"):
        times = []
        for i in range(runs):
            t = time.perf_counter()
            r = SC.scan(kind, save=True, now=pd.Timestamp("2026-12-16 15:31" if kind == "eod" else "2026-12-16 11:00", tz=M.IST))
            times.append(time.perf_counter() - t)
        out[kind] = {"first_s": round(times[0], 2), "next_s": round(statistics.median(times[1:]), 2),
                     "hits": r["hits"] if isinstance(r.get("hits"), int) else len(r.get("hits") or [])}
    return out


def bench_load(symbols):
    from . import data as D
    t = time.perf_counter()
    for s in symbols:
        for tf in ("1d", "60m", "5m"):
            D._load(s, tf)
    first = time.perf_counter() - t
    t = time.perf_counter()
    for s in symbols:
        for tf in ("1d", "60m", "5m"):
            D._load(s, tf)
    return {"first_s": round(first, 2), "again_s": round(time.perf_counter() - t, 2), "tables": 3 * len(symbols)}


def _download_all(syms, old, log):
    from . import data as D
    for s in syms:
        for tf in ("1d", "60m", "5m"):
            B.path(s, tf).unlink(missing_ok=True)
    D.STATE["errors"] = 0
    if old:
        os.environ["PANCHASUTRA_PLAIN_HTTP"] = "old"
    try:
        t = time.perf_counter()
        D.fetch_many(syms, [("1d", "5y"), ("60m", "6mo"), ("5m", "1mo")], label="speedbench", log=log,
                     **({"workers": 4, "pause": 0.25} if old else {}))
        took = time.perf_counter() - t
    finally:
        os.environ.pop("PANCHASUTRA_PLAIN_HTTP", None)
    got = sum(1 for s in syms for tf in ("1d", "60m", "5m") if B.path(s, tf).exists())
    return {"stocks": len(syms), "seconds": round(took, 1), "per_stock_s": round(took / len(syms), 2), "tables_saved": got,
            "tables_wanted": 3 * len(syms), "errors": D.STATE.get("errors", 0)}


def bench_yahoo(n, log=print):
    """Downloads first-run history for the same n stocks twice: the old way (a new connection per request, no gzip,
    4 threads, 0.25 s pause) and the new way (reused connections, gzip, 6 threads, 0.1 s pause)."""
    syms = YAHOO[:n]
    return {"before": _download_all(syms, True, log), "after": _download_all(syms, False, log)}


def run(stocks=300, yahoo=0, log=print):
    import app
    from . import data as D
    from . import soak
    symbols = [f"SB{i:04d}" for i in range(stocks)]
    u = {"fno": symbols[: stocks // 2], "cash": symbols, "fetched": time.time()}
    D.universe = lambda refresh=False: u
    t = time.perf_counter()
    soak.seed_history(symbols, "2026-12-16")
    log(f"speedbench: made-up history for {stocks} stocks in {time.perf_counter() - t:.1f}s")
    rep = {"stocks": stocks, "load": bench_load(symbols)}
    log(f"speedbench: loading bars {rep['load']}")
    rep["scans"] = bench_scans()
    log(f"speedbench: scans {rep['scans']}")
    srv = app.Server(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        rep["routes"] = bench_routes(srv.server_address[1], token=getattr(app, "TOKEN", None))
    finally:
        srv.shutdown()
    if yahoo:
        rep["yahoo"] = bench_yahoo(yahoo, log=log)
        log(f"speedbench: Yahoo download {rep['yahoo']}")
    return rep


def summarize(rep):
    r = rep["routes"]
    lines = [f"### Speed benchmark ({rep['stocks']} made-up stocks)", "",
             "| Asked for | First ask | Typical ask | Sent | Size |", "|---|---|---|---|---|"]
    for p in ROUTES:
        x = r[p]
        lines.append(f"| `{p}` | {x['first_ms']} ms | {x['median_ms']} ms | {x['bytes_sent'] / 1024:.1f} KB | {x['bytes'] / 1024:.1f} KB |")
    lines += ["", f"Connections opened for {r['_asks']} asks: {r['_connections']}."]
    s = rep["scans"]
    lines.append(f"Scans: intraday {s['intraday']['first_s']} s first, {s['intraday']['next_s']} s after; "
                 f"end of day {s['eod']['first_s']} s first, {s['eod']['next_s']} s after.")
    ld = rep["load"]
    lines.append(f"Loading {ld['tables']} stored tables: {ld['first_s']} s, again {ld['again_s']} s.")
    if rep.get("yahoo"):
        for when in ("before", "after"):
            y = rep["yahoo"][when]
            lines.append(f"Yahoo first-run download {when}, {y['stocks']} stocks: {y['seconds']} s ({y['per_stock_s']} s a stock), "
                         f"{y['tables_saved']} of {y['tables_wanted']} tables saved, {y['errors']} errors.")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stocks", type=int, default=300)
    ap.add_argument("--yahoo", type=int, default=0)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    rep = run(a.stocks, a.yahoo)
    text = summarize(rep)
    print(text)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(rep, f, indent=1, default=str)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
