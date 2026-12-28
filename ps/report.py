"""The end-of-day summary email (v0.3 part 6), the same for the PC and the cloud: subject, a plain-text and an HTML
body (inline CSS, no remote images, the logo's mark as cid:mark, under 200 KB) and a CSV of every hit.

Body: coverage and the market condition; Top 10 long and Top 10 short with their plans; hits per filter, new against
yesterday (your screeners too); the paper trading summary (PC only); data issues; where the prices came from, who sent
it, and that these are rule-based suggestions, not advice, paper trading only.
"""
import base64
import csv
import html
import io
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARK = ROOT / "web" / "mark-128.png"
MAX_HTML = 200_000
DISCLAIMER = "Rule-based suggestions, not advice. Paper trading only."
# the report's own colours, as a small theme block (emails cannot use the app's theme variables)
INK, MUTED, LINE, LONG, SHORT, BG = "rgb(20,26,38)", "rgb(88,99,121)", "rgb(227,232,240)", "rgb(11,107,97)", "rgb(156,66,7)", "rgb(243,245,249)"


def rupees(x, digits=2):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return "–"
    neg, x = x < 0, abs(x)
    whole, frac = f"{x:.{digits}f}".split(".") if digits else (f"{x:.0f}", "")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join(([head] if head else []) + parts + [tail])
    return ("-" if neg else "") + "₹" + whole + (f".{frac}" if digits else "")


def subject(day, n_long, n_short):
    return f"Panchasutra · End of day · {day:%a %d %b %Y} · {n_long} long · {n_short} short"


def build(d):
    """d: {day (date), source ('pc'|'cloud'), coverage (have, total), market (text), long [...], short [...],
    filters [{title, hits, new, yours}], hits [{symbol, filter, bias, close, entry, stop}], paper (text or None),
    issues [text], prices (text), partial (bool)} -> {subject, text, html, attachments, inline, partial}."""
    day, src = d["day"], d.get("source", "pc")
    have, total = d.get("coverage") or (0, 0)
    n_long, n_short = len({h["symbol"] for h in d.get("hits", []) if h.get("bias") == "bull"}), len({h["symbol"] for h in d.get("hits", []) if h.get("bias") == "bear"})
    subj = subject(day, n_long, n_short)
    by = "Sent by your PC" if src == "pc" else "Sent by the cloud scan (no paper trading section)"
    lines = [subj, "", f"Coverage: {have}/{total} stocks" + (" (partial: not every stock had today's close)" if d.get("partial") else ""),
             f"Market: {d.get('market') or 'not known'}", ""]
    tables = []
    for side, rows in (("Top 10 long", d.get("long", [])), ("Top 10 short", d.get("short", []))):
        lines.append(side)
        trs = []
        for i, r in enumerate(rows[:10], 1):
            word = "sell below" if side.endswith("short") else "buy above"
            t = (f"{i:>2}. {r['symbol']:<12} {r.get('counts', '')}  close {rupees(r.get('close'))}  {word} {rupees(r.get('entry'))}"
                 f"  stop {rupees(r.get('stop'))}  T1 {rupees(r.get('target1'))}  T2 {rupees(r.get('target2'))}"
                 f"  qty {r.get('qty') or '–'} (risk {rupees(r.get('risk_rupees'), 0)})")
            lines.append(t)
            trs.append("<tr>" + "".join(f"<td style='padding:3px 6px;border-bottom:1px solid {LINE}'>{html.escape(str(c))}</td>" for c in (
                i, r["symbol"], r.get("counts", ""), rupees(r.get("close")), rupees(r.get("entry")), rupees(r.get("stop")),
                rupees(r.get("target1")), rupees(r.get("target2")), f"{r.get('qty') or '–'} · {rupees(r.get('risk_rupees'), 0)}")) + "</tr>")
        if not rows:
            lines.append("    none today")
        lines.append("")
        head = "".join(f"<th style='text-align:left;padding:3px 6px;color:{MUTED}'>{h}</th>" for h in
                       ("#", "Stock", "Score", "Close", "Buy above" if side.endswith("long") else "Sell below", "Stop", "T1", "T2", "Qty · risk"))
        tables.append(f"<h3 style='margin:18px 0 6px;color:{LONG if side.endswith('long') else SHORT}'>{side}</h3>"
                      f"<table style='border-collapse:collapse;font-size:13px'><tr>{head}</tr>{''.join(trs) or '<tr><td>none today</td></tr>'}</table>")
    lines.append("Hits per filter (new against yesterday)")
    frows = []
    for f in d.get("filters", []):
        lines.append(f"  {f['title']}: {f['hits']} ({f['new']} new)" + (" · yours" if f.get("yours") else ""))
        frows.append(f"<tr><td style='padding:2px 6px'>{html.escape(f['title'])}{' · yours' if f.get('yours') else ''}</td>"
                     f"<td style='padding:2px 6px'>{f['hits']}</td><td style='padding:2px 6px'>{f['new']} new</td></tr>")
    lines.append("")
    if src == "pc" and d.get("paper"):
        lines += ["Paper trading", "  " + d["paper"], ""]
    issues = d.get("issues") or []
    lines += ["Data issues"] + [f"  - {x}" for x in issues] + (["  none"] if not issues else []) + [""]
    lines += [f"Prices: {d.get('prices') or 'stored daily bars'}", by, DISCLAIMER]
    text = "\n".join(lines)
    paper = f"<h3 style='margin:18px 0 6px'>Paper trading</h3><p>{html.escape(d['paper'])}</p>" if src == "pc" and d.get("paper") else ""
    body = (f"<div style='font-family:Segoe UI,Arial,sans-serif;color:{INK};background:{BG};padding:16px'>"
            f"<div style='background:white;padding:18px;border-radius:10px;max-width:900px'>"
            f"<table><tr><td><img src='cid:mark' width='40' height='40' alt=''></td>"
            f"<td style='padding-left:10px'><b style='font-size:18px'>Panchasutra · End of day</b><br>"
            f"<span style='color:{MUTED}'>{day:%a %d %b %Y} · {n_long} long · {n_short} short</span></td></tr></table>"
            f"<p>Coverage: <b>{have}/{total}</b> stocks{' (partial)' if d.get('partial') else ''} · Market: {html.escape(d.get('market') or 'not known')}</p>"
            + "".join(tables) +
            f"<h3 style='margin:18px 0 6px'>Hits per filter</h3><table style='font-size:13px'>{''.join(frows)}</table>{paper}"
            f"<h3 style='margin:18px 0 6px'>Data issues</h3><ul>{''.join(f'<li>{html.escape(x)}</li>' for x in issues) or '<li>none</li>'}</ul>"
            f"<p style='color:{MUTED};font-size:12px'>Prices: {html.escape(d.get('prices') or 'stored daily bars')} · {by}<br>{DISCLAIMER}</p>"
            "</div></div>")
    if len(body.encode()) > MAX_HTML:                    # never more than 200 KB: the tables are cut, the CSV has all
        body = body[: MAX_HTML - 200] + "<p>(cut short: every hit is in the attached CSV)</p></div></div>"
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["symbol", "filter", "side", "close", "entry", "stop"])
    for h in d.get("hits", []):
        w.writerow([h["symbol"], h.get("filter", ""), "long" if h.get("bias") == "bull" else "short" if h.get("bias") == "bear" else "",
                    h.get("close", ""), h.get("entry", ""), h.get("stop", "")])
    inline = [{"cid": "mark", "mime": "image/png", "base64": base64.b64encode(MARK.read_bytes()).decode()}] if MARK.exists() else []
    return {"subject": subj, "text": text, "html": body, "partial": bool(d.get("partial")),
            "attachments": [{"name": f"panchasutra-hits-{day:%Y-%m-%d}.csv", "mime": "text/csv",
                             "base64": base64.b64encode(out.getvalue().encode()).decode()}], "inline": inline}


def failure(day, reason, last_good=None, source="cloud"):
    """The last attempt's email when the scan failed: a trading day is never silent."""
    subj = f"Panchasutra · End-of-day scan failed today · {day:%a %d %b %Y}"
    text = "\n".join([subj, "", f"Why: {reason}", f"Last good end-of-day scan: {last_good or 'none on record'}", "",
                      "Sent by your PC" if source == "pc" else "Sent by the cloud scan", DISCLAIMER])
    return {"subject": subj, "text": text, "html": "<pre style='font-family:Segoe UI,Arial,sans-serif'>" + html.escape(text) + "</pre>",
            "attachments": [], "inline": [], "partial": True}


def gather(day, source, coverage, prices, partial=False, issues=None):
    """The report's figures from today's saved end-of-day scan (store, score, plan, market condition, paper)."""
    from . import marketcheck as MC
    from . import plan as PLAN
    from . import scanner as SC
    from . import score as SCORE
    from . import store as S
    scan = S.latest_scan("eod", day.isoformat())
    gone = {f["id"] for f in SC.removed_filters()}               # screeners removed since the scan
    hits = [h for h in S.hits(scan["id"]) if h["filter_id"] not in gone] if scan else []
    stats = {s["symbol"]: s for s in (S.stats(scan["id"]) if scan else [])}
    fl = {f["id"]: f for f in SC.filters(all_=True)}
    # yesterday: the last scan of an earlier day (a day can have several scans)
    prev = next((s for s in S.scans("eod", 30) if (s.get("as_of") or "")[:10] < day.isoformat()), None)
    prev_hits = {(h["filter_id"], h["symbol"]) for h in S.hits(prev["id"])} if prev else set()
    top = SCORE.top("eod", 60).get("top", []) if scan else []

    st = None
    if source == "pc":                       # the quantities the app shows: your capital and risk, the market's condition
        try:
            from . import paper as PAPER
            st = PAPER.settings()
        except Exception:
            pass

    def plan(sym, bias):
        return PLAN.for_symbol(sym, "eod", bias, st) or {}

    def row(a):
        p = MC.sized(plan(a["symbol"], "bear" if a["direction"] == "short" else "bull"), mk if st else None)
        return {"symbol": a["symbol"], "counts": a.get("counts", ""), "close": (stats.get(a["symbol"]) or {}).get("close"), **p}
    try:
        mk = MC.state()
    except Exception:
        mk = None
    long_ = [row(a) for a in top if a.get("direction") == "long"][:10]
    short = [row(a) for a in top if a.get("direction") == "short"][:10]
    per = {}
    for h in hits:
        f = per.setdefault(h["filter_id"], {"title": (fl.get(h["filter_id"]) or {}).get("title", f"#{h['filter_id']}"), "hits": 0, "new": 0,
                                            "yours": h["filter_id"] >= 1000})
        f["hits"] += 1
        f["new"] += (h["filter_id"], h["symbol"]) not in prev_hits
    market = mk.get("text") if mk and mk.get("known") else None
    paper = None
    if source == "pc":
        try:
            from . import paper as PAPER
            v = PAPER.view()
            t = v["totals"]
            paper = (f"today {rupees(t['day'])}, open trades {rupees(t['unrealized'])} ({len(v['open'])} open), "
                     f"booked all time {rupees(t['realized'])} over {t['closed']} finished trades")
        except Exception as e:
            paper = f"could not be read ({type(e).__name__})"           # said, not silently left out
    note = (scan or {}).get("note") or ""
    return {"day": day, "source": source, "coverage": coverage, "market": market, "long": long_, "short": short,
            "filters": sorted(per.values(), key=lambda f: -f["hits"]), "paper": paper, "partial": partial, "prices": prices,
            "issues": list(issues or []) + ([note] if note else []),
            "hits": [{"symbol": h["symbol"], "filter": (fl.get(h["filter_id"]) or {}).get("title", h["filter_id"]), "bias": h["bias"],
                      "close": (stats.get(h["symbol"]) or {}).get("close"),
                      **{k: v for k, v in plan(h["symbol"], h["bias"]).items() if k in ("entry", "stop")}} for h in hits]}
