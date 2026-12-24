"""Chartink match: compare each of the 28 filters' stock list with Chartink's own results for the same screener.

    python -m ps.chartink_match                 # today (run after the close), every filter
    python -m ps.chartink_match --days 25       # also the past 25 trading days from Chartink's backtest (daily filters)
    python -m ps.chartink_match --csv exports/  # Chartink results you saved yourself: <filter id>_<YYYY-MM-DD>.csv

It reads each screener's scan from its Chartink page, asks Chartink for the stocks it lists, downloads the same
stocks' prices from Yahoo, runs our filter on them and reports, per filter and day: stocks both list, stocks only
Chartink lists (we miss them), and stocks only we list (Chartink doesn't). Small differences are expected where
Yahoo's prices differ from Chartink's (adjusted prices, a late last tick)."""
import argparse
import csv
import datetime as dt
import html
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

from sm import market as M

from . import data as D
from . import engine as E
from . import scanner as SC

BASE = "https://chartink.com"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}


class Chartink:
    def __init__(self, pause=1.0):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.pause = pause
        self.token = None

    def _open(self, url, data=None, headers=None, timeout=40):
        h = {**UA, **(headers or {})}
        req = urllib.request.Request(url, data=data, headers=h)
        with self.op.open(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
        time.sleep(self.pause)
        return body

    def page(self, url):
        body = self._open(url, headers={"Accept": "text/html"})
        m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', body)
        if m:
            self.token = m.group(1)
        return body

    def post(self, path, fields, referer):
        if not self.token:
            raise ValueError("no CSRF token from Chartink's page")
        data = urllib.parse.urlencode(fields).encode()
        body = self._open(BASE + path, data=data, headers={
            "X-CSRF-TOKEN": self.token, "X-Requested-With": "XMLHttpRequest", "Referer": referer, "Origin": BASE,
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8", "Accept": "application/json, text/javascript, */*; q=0.01"})
        return json.loads(body)

    def results(self, clause, referer):
        d = self.post("/screener/process", {"scan_clause": clause}, referer)
        return {r.get("nsecode") for r in d.get("data") or [] if r.get("nsecode")}

    def backtest(self, clause, referer):
        """{date: set of stocks} from Chartink's backtest of this scan (daily screeners). Empty if not offered."""
        d = self.post("/backtest/process", {"scan_clause": clause}, referer)
        self.last_raw = d
        return parse_backtest(d)


def describe(x, depth=0, name="answer"):
    """The shape of a JSON answer, a line per level, with a short sample (for reading Chartink's format from a log)."""
    pad = "  " * depth
    if isinstance(x, dict):
        out = [f"{pad}{name}: dict with {len(x)} keys"]
        if depth < 3:
            for k in list(x)[:12]:
                out += describe(x[k], depth + 1, repr(k))
        return out
    if isinstance(x, list):
        out = [f"{pad}{name}: list of {len(x)}"]
        if x and depth < 4:
            out += describe(x[0], depth + 1, "[0]")
            if len(x) > 1 and depth < 2:
                out += describe(x[-1], depth + 1, "[-1]")
        return out
    return [f"{pad}{name}: {type(x).__name__} {str(x)[:60]!r}"]


def parse_backtest(d):
    """{date: stocks} from Chartink's backtest answer. Its shape (read from a real answer): metaData[0].tradeTimes is
    one time per day (midnight IST, oldest first) and aggregatedStockList holds one list of stocks per time."""
    out = {}
    meta = d.get("metaData") or []
    lists = d.get("aggregatedStockList") or []
    times = []
    for m in meta:
        if isinstance(m, dict):
            times += list(m.get("tradeTimes") or [])
    flat = bool(lists) and all(isinstance(x, list) and all(not isinstance(y, list) for y in x) for x in lists)
    if flat and len(lists) == len(times):
        pairs = zip(times, lists)                    # the real shape: one list of stocks per day
    elif len(lists) == 1 and isinstance(lists[0], list) and len(lists[0]) == len(times):
        pairs = zip(times, lists[0])                 # the same, nested one level deeper
    else:
        pairs = []
    for ts, group in pairs:
        day = dt.datetime.fromtimestamp(ts / 1000 if ts > 1e11 else ts, M.IST).date()
        if isinstance(group, str):
            group = [group]
        out.setdefault(day, set()).update(x for x in group if isinstance(x, str) and x and x == x.upper())
    return out


def scan_clause(page):
    """The scan clause Chartink keeps in the screener's page (several places, depending on the page version)."""
    text = html.unescape(page)
    pats = [r'name="scan_clause"[^>]*>(.*?)</textarea>', r'"scan_clause"\s*:\s*"((?:[^"\\]|\\.)*)"',
            r"scan_clause\s*[:=]\s*'((?:[^'\\]|\\.)*)'", r'scan_clause\s*[:=]\s*"((?:[^"\\]|\\.)*)"',
            r'"atlas_query"\s*:\s*"((?:[^"\\]|\\.)*)"', r'data-scan-clause="([^"]*)"']
    for p in pats:
        m = re.search(p, text, re.S)
        if m and "(" in m.group(1):
            c = m.group(1)
            try:
                c = json.loads(f'"{c}"')
            except ValueError:
                pass
            return c.strip()
    return None


def diagnose(page):
    i = page.find("scan_clause")
    return {"length": len(page), "has_scan_clause": i >= 0, "around": page[max(0, i - 200): i + 300] if i >= 0 else page[:300]}


def segment(clause):
    m = re.match(r"\s*\(\s*\{([^}]+)\}", clause or "")
    return m.group(1) if m else None


# ----------------------------------------------------------------------------- our side
def prepare(symbols, log=print, workers=4):
    """Yahoo prices for these stocks (daily 5 years, hourly 2 years, 5-minute 60 days)."""
    D.fetch_many(sorted(symbols), [("1d", "5y"), ("60m", "730d"), ("5m", "60d")], workers=workers, label="Chartink match", log=log, pause=0.1)


def _cut(df, day, intraday):
    if df is None:
        return None
    if intraday:
        return df[df.index.date <= day]
    return df[pd.DatetimeIndex(df.index).date <= day]


def ours(day, filters, symbols, today):
    """Our hits per filter on `day` (one scan for all the filters), on prices up to and including that day."""
    def frames_fn(sym, tfs):
        if day == today:
            return D.frames(sym, tfs, today=day)
        orig = D._load
        D._load = lambda s, tf: _cut(orig(s, tf), day, tf != "1d")
        try:
            return D.frames(sym, tfs, today=day)
        finally:
            D._load = orig

    u = {"cash": sorted(symbols), "fno": sorted(symbols)}
    out = {f["id"]: set() for f in filters}
    old_f = SC.filters
    for kind in ("eod", "intraday"):
        fs = [f for f in filters if f["scan"] == kind]
        if not fs:
            continue
        SC.filters = lambda all_=False, fs=fs: fs
        try:
            r = SC.scan(kind, frames_fn=frames_fn, universe=u, today=day, save=False, now=pd.Timestamp(f"{day} 16:00", tz=M.IST))
        finally:
            SC.filters = old_f
        for h in r["hits"]:
            out[h["filter_id"]].add(h["symbol"])
    return out


def compare(ck, us, universe):
    both = ck & us
    miss = (ck - us) & universe
    extra = us - ck
    outside = ck - universe
    rec = len(both) / len(ck & universe) if ck & universe else None
    prec = len(both) / len(us) if us else None
    return {"chartink": len(ck), "ours": len(us), "both": len(both), "only_chartink": sorted(miss), "only_ours": sorted(extra),
            "outside_our_list": len(outside), "recall": rec, "precision": prec}


# Other readings of a Chartink clause, scored next to ours. Chartink writes "1 day ago max( 10 , daily high )"; the
# filters read it as the 10-day high, but Chartink may take it as the larger of 10 and yesterday's high (that is,
# yesterday's high for any stock above 10). Each entry: (what the reading is, rule to swap, rules to put instead).
VARIANTS = {
    8: ("max(10, high) as the larger of 10 and yesterday's high", "d.max_high10[-1]",
        [{"field": "d.close", "op": ">", "ref": "d.high[-1]"}]),
    9: ("min(10, low) as the smaller of 10 and yesterday's low", "d.min_low10[-1]",
        [{"field": "d.close", "op": "<", "ref": "d.low[-1]"}, {"field": "d.close", "op": "<", "ref": 10}]),
}


def variant(f):
    v = VARIANTS.get(f["id"])
    if not v:
        return None
    _, ref, put = v
    rules = []
    for r in f["all"]:
        rules.extend(put if r.get("ref") == ref else [r])
    return {**f, "id": 1000 + f["id"], "all": rules}


# ----------------------------------------------------------------------------- main
def run(days=0, csv_dir=None, only=None, log=print):
    fl = [f for f in SC.filters(all_=True) if (not only or f["id"] in only) and not f.get("custom_tf")]   # a custom timeframe is not Chartink's
    today = last_session(M.now_ist())
    if M.now_ist().hour * 60 + M.now_ist().minute < 15 * 60 + 35:
        log("chartink match: the market is still open or it is early; run after 15:35 IST for a fair comparison")
    ck = Chartink()
    clauses, live, back, errors = {}, {}, {}, {}
    shown = False
    for f in fl:
        url = f.get("source")
        try:
            page = ck.page(url)
            c = scan_clause(page)
            if not c:
                errors[f["id"]] = {"error": "no scan clause on the page", **diagnose(page)}
                continue
            clauses[f["id"]] = c
            live[f["id"]] = ck.results(c, url)
            if days and f["scan"] == "eod":
                try:
                    back[f["id"]] = ck.backtest(c, url)
                    if not shown and getattr(ck, "last_raw", None) is not None:
                        shown = True
                        log("chartink backtest answer shape (filter #%d):\n%s" % (f["id"], "\n".join(describe(ck.last_raw))))
                except Exception as e:
                    errors.setdefault(f["id"], {})["backtest"] = str(e)[:200]
        except Exception as e:
            errors[f["id"]] = {"error": str(e)[:300]}
        log(f"chartink #{f['id']}: {len(live.get(f['id'], []))} stocks" + (f" (error: {errors[f['id']]})" if f["id"] in errors else ""))
    from_csv = read_csv_dir(csv_dir) if csv_dir else {}
    # the stock lists: F&O and the cash market as the app knows them, plus everything Chartink listed
    u = D.universe()
    fno = set(u.get("fno") or [])
    seg = {}
    for fid, c in clauses.items():
        s = segment(c)
        if s and s not in seg:
            try:
                seg[s] = ck.results(f"( {{{s}}} ( latest close > 0 ) )", BASE)
            except Exception:
                seg[s] = set()
    if not fno:
        fno = max(seg.values(), key=len, default=set()) if seg else set()
    cash = set(u.get("cash") or []) | fno
    want = set(fno) | set().union(*live.values()) if live else set(fno)
    for d in back.values():
        for dd, s in d.items():
            if len(want) < 1500:
                want |= s
    for d in from_csv.values():
        for s in d.values():
            want |= s
    log(f"chartink match: downloading Yahoo prices for {len(want)} stocks")
    prepare(want, log=log)
    report = {"today": today.isoformat(), "filters": {}, "errors": errors, "clauses": clauses,
              "segments": {k: len(v) for k, v in seg.items()}, "our_lists": {"fno": len(fno), "cash": len(cash)}}
    days_wanted = sorted({dd for d in back.values() for dd in d if dd < today})[-days:] if days else []
    by_day = {}                       # day -> {filter id: Chartink's stocks}
    for f in fl:
        fid = f["id"]
        report["filters"][fid] = {"title": f["title"], "scan": f["scan"], "days": {}}
        if fid in live:
            by_day.setdefault(today, {})[fid] = live[fid]
        for dd in days_wanted:
            if dd in back.get(fid, {}):
                by_day.setdefault(dd, {})[fid] = back[fid][dd]
        for dd, st in (from_csv.get(fid) or {}).items():
            by_day.setdefault(dd, {})[fid] = st
    byid = {f["id"]: f for f in fl}
    ours_by_day = {}
    for dd in sorted(by_day):
        cks = by_day[dd]
        lists = {fid: ((fno if byid[fid]["universe"] == "fno_stocks" else cash) & want) for fid in cks}
        syms = set().union(*lists.values(), *cks.values())
        alt = [v for v in (variant(byid[fid]) for fid in cks) if v]
        us = ours(dd, [byid[fid] for fid in cks] + alt, syms, today)
        ours_by_day[dd] = {fid: us.get(fid, set()) & (lists[fid] | ck_set) for fid, ck_set in cks.items()}
        for fid, ck_set in cks.items():
            r = compare(ck_set, ours_by_day[dd][fid], lists[fid])
            both = ck_set & ours_by_day[dd][fid]
            r["no_prices"] = sorted(s for s in ck_set if s not in both and not _has_bar(s, dd))
            judged = len(ck_set) - len(r["no_prices"])                  # Chartink's stocks we could have listed
            r["recall"] = r["both"] / judged if judged else None
            report["filters"][fid]["days"][dd.isoformat()] = r
            if fid in VARIANTS:
                va = us.get(1000 + fid, set()) & (lists[fid] | ck_set)
                vr = compare(ck_set, va, lists[fid])
                vr["recall"] = vr["both"] / judged if judged else None
                report.setdefault("variants", {}).setdefault(fid, {"reading": VARIANTS[fid][0], "days": {}})["days"][dd.isoformat()] = vr
    report["gaps"] = gap_causes(report, byid)
    report["shift"] = shift_check(by_day, ours_by_day)
    report["live_vs_backtest"] = {fid: _jaccard(live[fid], b[max(b)]) | {"day": max(b).isoformat()}
                                  for fid, b in back.items() if b and fid in live}
    return report


NEAR = 0.01          # a condition within 1% of its threshold could flip on a small difference in the price data


def _frames_on(sym, day, tfs):
    orig = D._load
    D._load = lambda s, tf: _cut(orig(s, tf), day, tf != "1d")
    try:
        return D.frames(sym, tfs, today=day)
    finally:
        D._load = orig


def _margin(r):
    v = r.get("values") or {}
    if "lhs" in v and "rhs" in v and v["lhs"] is not None and v["rhs"] is not None:
        return abs(v["lhs"] - v["rhs"]) / max(abs(v["rhs"]), 1e-9)
    if "lhs" in v and "lo" in v:
        return min(abs(v["lhs"] - v["lo"]), abs(v["lhs"] - v["hi"])) / max(abs(v["hi"]), 1e-9)
    return None


def _label(text):
    """A condition's wording without its numbers: "RSI 14 57.9 > 58" -> "RSI 14 > 58"-ish, good enough to group by."""
    return re.sub(r"\s+", " ", re.sub(r"(?<![A-Za-z(])-?\d+(\.\d+)?(?![\d)])", "", text)).strip()[:90]


def gap_causes(rep, byid, per_filter_cap=60):
    """Why the app and Chartink disagree, per filter, from the disagreeing stocks themselves.

    For Chartink's stocks the app missed: which of the app's conditions failed, and how often it failed by less than
    1% (a small price difference, not a different rule). For the app's extra stocks: how many passed every condition
    with one of them within 1% of its threshold. Chartink's data (NSE's official close and volume) and the Yahoo
    prices this check uses differ slightly, so near misses point at the data; far misses point at the rule."""
    out = {}
    for fid, f in rep["filters"].items():
        flt = byid.get(fid)
        if not flt or flt["scan"] != "eod":
            continue
        tfs = E.timeframes(flt)
        miss, extra, n_miss, n_extra, near_miss, near_extra = {}, 0, 0, 0, 0, 0
        for day, r in sorted(f["days"].items()):
            if day >= rep["today"]:
                continue
            dd = dt.date.fromisoformat(day)
            nop = set(r.get("no_prices", []))
            for side in ("only_chartink", "only_ours"):
                for sym in r[side]:
                    if sym in nop or (n_miss if side == "only_chartink" else n_extra) >= per_filter_cap:
                        continue
                    try:
                        ev = E.evaluate(_frames_on(sym, dd, tfs), flt)
                    except Exception:
                        continue
                    if side == "only_chartink":
                        n_miss += 1
                        fails = [c for c in ev["conditions"] if c["ok"] is False]
                        if not fails:
                            continue
                        for c in fails:
                            miss[_label(c["text"])] = miss.get(_label(c["text"]), 0) + 1
                        m = [_margin(c) for c in fails]
                        if len(fails) == 1 and m[0] is not None and m[0] < NEAR:
                            near_miss += 1
                    else:
                        n_extra += 1
                        ms = [x for x in (_margin(c) for c in ev["conditions"]) if x is not None]
                        if ms and min(ms) < NEAR:
                            near_extra += 1
        if not (n_miss or n_extra):
            continue
        top = sorted(miss.items(), key=lambda kv: -kv[1])[:2]
        out[fid] = {"missed": n_miss, "missed_near": near_miss, "missed_fails": [{"condition": k, "stocks": v} for k, v in top],
                    "extra": n_extra, "extra_near": near_extra}
    return out


def gap_text(g):
    """One plain sentence from gap_causes for a filter."""
    parts = []
    if g.get("missed"):
        if g["missed_fails"]:
            c = g["missed_fails"][0]
            parts.append(f"of {g['missed']} stocks Chartink listed and the app didn't, {c['stocks']} failed \"{c['condition']}\" "
                         f"on the app's prices, {g['missed_near']} by less than 1%")
        else:
            parts.append(f"{g['missed']} stocks Chartink listed pass every condition on the app's prices today (a different day's data)")
    if g.get("extra"):
        parts.append(f"of {g['extra']} stocks only the app listed, {g['extra_near']} had a condition within 1% of its threshold")
    return "; ".join(parts) + "." if parts else ""


def last_session(now):
    """The trading day Chartink's live list belongs to: today after the close, else the last trading day before it
    (on a weekend or holiday, or before 15:35, the list is the previous session's)."""
    d = now.date()
    if not (M.is_trading_day(d) and now.hour * 60 + now.minute >= 15 * 60 + 35):
        d -= dt.timedelta(days=1)
        for _ in range(10):
            if M.is_trading_day(d):
                break
            d -= dt.timedelta(days=1)
    return d


def per_filter(rep):
    """{filter id: {recall, precision, chartink, ours, both, days}} and the overall figures, for the app and the docs.
    recall: the share of Chartink's stocks (that we have prices for) the app also lists; precision: the share of the
    app's stocks that Chartink also lists."""
    out, tot = {}, {"chartink": 0, "ours": 0, "both": 0}
    for fid, f in rep["filters"].items():
        ds = list(f["days"].values())
        if not ds:
            continue
        judged = sum(x["chartink"] - len(x.get("no_prices", [])) for x in ds)
        u = sum(x["ours"] for x in ds)
        b = sum(x["both"] for x in ds)
        out[str(fid)] = {"recall": round(b / judged, 3) if judged else None, "precision": round(b / u, 3) if u else None,
                         "chartink": judged, "ours": u, "both": b, "days": len(ds)}
        tot["chartink"] += judged
        tot["ours"] += u
        tot["both"] += b
    overall = {"recall": round(tot["both"] / tot["chartink"], 3) if tot["chartink"] else None,
               "precision": round(tot["both"] / tot["ours"], 3) if tot["ours"] else None, **tot}
    for fid, g in (rep.get("gaps") or {}).items():
        if str(fid) in out:
            out[str(fid)]["gap"] = gap_text(g)
    return {"date": rep.get("today"), "filters": out, "overall": overall, "segments": rep.get("segments"), "our_lists": rep.get("our_lists")}


def _has_bar(sym, day):
    try:
        d = D._load(sym, "1d")
        return d is not None and (pd.DatetimeIndex(d.index).date == day).any()
    except Exception:
        return False


def _jaccard(a, b):
    return {"a": len(a), "b": len(b), "both": len(a & b), "jaccard": len(a & b) / len(a | b) if a | b else None}


def shift_check(by_day, ours_by_day):
    """Overlap of Chartink's day D with our day D-1, D and D+1, over all filters: if D-1 or D+1 overlaps far more,
    the two sides are dated differently."""
    days = sorted(ours_by_day)
    out = {}
    for k in (-1, 0, 1):
        both = ck_n = 0
        for i, dd in enumerate(days):
            j = i + k
            if not 0 <= j < len(days):
                continue
            for fid, ck_set in by_day[dd].items():
                us = ours_by_day[days[j]].get(fid)
                if us is None:
                    continue
                both += len(ck_set & us)
                ck_n += len(ck_set)
        out[str(k)] = {"both": both, "chartink": ck_n, "recall": both / ck_n if ck_n else None}
    return out


def samples(rep, n=3):
    """A few stocks each side disagrees on, on the latest past day, with their last four daily bars."""
    lines = []
    for fid, f in sorted(rep["filters"].items()):
        past = [d for d in sorted(f["days"]) if d < rep["today"]]
        if not past:
            continue
        day = past[-1]
        r = f["days"][day]
        for side in ("only_chartink", "only_ours"):
            for s in r[side][:n]:
                d = D._load(s, "1d")
                if d is None:
                    lines.append(f"#{fid} {day} {side} {s}: no prices")
                    continue
                d = d[pd.DatetimeIndex(d.index).date <= dt.date.fromisoformat(day)].tail(4)
                bars = " | ".join(f"{pd.Timestamp(i).date()} H{row.high:.2f} L{row.low:.2f} C{row.close:.2f} V{row.volume:.0f}"
                                  for i, row in d.iterrows())
                lines.append(f"#{fid} {day} {side} {s}: {bars}")
    return lines


def read_csv_dir(path):
    """<filter id>_<YYYY-MM-DD>.csv files saved from Chartink (a column named Symbol or nsecode)."""
    out = {}
    for p in Path(path).glob("*.csv"):
        m = re.match(r"(\d+)_(\d{4}-\d{2}-\d{2})", p.stem)
        if not m:
            continue
        with open(p, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        col = next((c for c in (rows[0].keys() if rows else []) if c.lower() in ("symbol", "nsecode", "nse code")), None)
        if col:
            out.setdefault(int(m[1]), {})[dt.date.fromisoformat(m[2])] = {r[col].strip() for r in rows if r[col].strip()}
    return out


def summarize(rep):
    lines = [f"### Chartink match ({rep['today']})", "", "| # | Filter | Days | Chartink | Ours | Both | Recall | Precision |", "|---|---|---|---|---|---|---|---|"]
    tot = {"ck": 0, "us": 0, "both": 0}
    for fid, f in sorted(rep["filters"].items()):
        ds = f["days"]
        if not ds:
            err = rep["errors"].get(fid, {}).get("error", "no Chartink results")
            lines.append(f"| {fid} | {f['title']} | 0 | | | | | {err[:60]} |")
            continue
        c = sum(x["chartink"] for x in ds.values())
        u = sum(x["ours"] for x in ds.values())
        b = sum(x["both"] for x in ds.values())
        inside = sum(x["chartink"] - len(x.get("no_prices", [])) for x in ds.values())     # never fewer than "both"
        tot["ck"] += inside
        tot["us"] += u
        tot["both"] += b
        rec = f"{b / inside:.0%}" if inside else "-"
        pre = f"{b / u:.0%}" if u else "-"
        lines.append(f"| {fid} | {f['title']} | {len(ds)} | {c} | {u} | {b} | {rec} | {pre} |")
    days = {}
    for f in rep["filters"].values():
        for dd, x in f["days"].items():
            a = days.setdefault(dd, [0, 0, 0])
            a[0] += x["chartink"]
            a[1] += x["ours"]
            a[2] += x["both"]
    if days:
        lines += ["", "| Day | Chartink | Ours | Both |", "|---|---|---|---|"]
        lines += [f"| {dd} | {a[0]} | {a[1]} | {a[2]} |" for dd, a in sorted(days.items())]
    weak = []
    for fid, f in sorted(rep["filters"].items()):
        ds = f["days"].values()
        c, u, b = sum(x["chartink"] for x in ds), sum(x["ours"] for x in ds), sum(x["both"] for x in ds)
        if max(c, u) >= 5 and (b < 0.7 * max(c, u)) and fid in (rep.get("clauses") or {}):
            weak.append(f"- #{fid} {f['title']}: `{rep['clauses'][fid]}`")
    if weak:
        lines += ["", "Chartink's scan for the filters that match least:"] + weak
    for fid, v in sorted((rep.get("variants") or {}).items()):
        f = rep["filters"].get(fid) or {}
        def tot3(ds):
            ds = list(ds)
            return sum(x["chartink"] for x in ds), sum(x["ours"] for x in ds), sum(x["both"] for x in ds)
        c0, u0, b0 = tot3((f.get("days") or {}).values())
        c1, u1, b1 = tot3(v["days"].values())
        pct = lambda a, b: f"{a / b:.0%}" if b else "-"
        lines.append(f"- #{fid} read with {v['reading']}: Chartink {c1}, ours {u1}, both {b1}, recall {pct(b1, c1)}, "
                     f"precision {pct(b1, u1)} (as written: recall {pct(b0, c0)}, precision {pct(b0, u0)})")
    gaps = rep.get("gaps") or {}
    if gaps:
        lines += ["", "Why they disagree (from the disagreeing stocks, on the prices this check uses):"]
        lines += [f"- #{fid}: {gap_text(g)}" for fid, g in sorted(gaps.items()) if gap_text(g)]
    sh = rep.get("shift") or {}
    if sh:
        lines += ["", "Day alignment check (all filters): " + ", ".join(
            f"our day {'D' if k == '0' else 'D' + ('+1' if k == '1' else '-1')}: {v['recall']:.0%}" for k, v in sh.items() if v["recall"] is not None)]
    lv = rep.get("live_vs_backtest") or {}
    if lv:
        js = [v["jaccard"] for v in lv.values() if v["jaccard"] is not None]
        if js:
            lines.append(f"Chartink's own backtest for its latest day vs its live list: average overlap {sum(js) / len(js):.0%}.")
    nop = sum(len(x.get("no_prices", [])) for f in rep["filters"].values() for x in f["days"].values())
    if nop:
        lines.append(f"Chartink stocks with no daily bar in our data on that day: {nop}.")
    if rep.get("segments"):
        lines.append("Chartink's stock lists named in the scans: " + ", ".join(f"{{{k}}} {v} stocks" for k, v in rep["segments"].items())
                     + f"; the app's F&O list has {rep.get('our_lists', {}).get('fno')} stocks.")
    if tot["ck"] or tot["us"]:
        lines += ["", f"All filters: recall {tot['both'] / max(tot['ck'], 1):.0%} (Chartink's stocks we also list), "
                      f"precision {tot['both'] / max(tot['us'], 1):.0%} (our stocks Chartink also lists)."]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ps.chartink_match", description=__doc__.split("\n\n")[0])
    ap.add_argument("--days", type=int, default=0, help="also compare this many past days from Chartink's backtest")
    ap.add_argument("--csv", help="a folder of Chartink exports named <filter id>_<YYYY-MM-DD>.csv")
    ap.add_argument("--only", help="filter ids, comma separated")
    ap.add_argument("--json", help="write the full report here")
    a = ap.parse_args(argv)
    only = {int(x) for x in a.only.split(",")} if a.only else None
    rep = run(days=a.days, csv_dir=a.csv, only=only)
    text = summarize(rep)
    print("\n".join(samples(rep)))
    print(text)
    print("CHARTINK_SUMMARY_JSON " + json.dumps(per_filter(rep), separators=(",", ":")))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(rep, f, indent=1, default=str)
    s = os.environ.get("GITHUB_STEP_SUMMARY")
    if s:
        with open(s, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
