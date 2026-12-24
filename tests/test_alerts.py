"""v0.3 part 5: intraday notifications. New today only, one toast per scan with at most 4 lines and '+N more',
the settings (filters, side, families, suspect prices), mute for today, after the cutoff, and scanning off."""
import datetime as dt

import pytest

from ps import alerts as AL, events as EV, scanner as SC, store as S
from sm import market as M

FL = [{"id": 4, "title": "Bullish breakout", "family": "range"}, {"id": 9, "title": "Bearish breakdown", "family": "rsi"},
      {"id": 5, "title": "Bullish DMI", "family": "dmi"}, {"id": 6, "title": "Another DMI", "family": "dmi"},
      {"id": 1001, "title": "My screener", "family": "custom"}]


def h(sym, fid=4, bias="bull", **det):
    return {"filter_id": fid, "symbol": sym, "bias": bias, "details": det}


def at(hh, mm):
    return dt.datetime(2026, 12, 22, hh, mm, tzinfo=M.IST)


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(S, "DB", tmp_path / "ps.db")
    monkeypatch.setattr(S, "_READY", False, raising=False)
    st = dict(SC.DEFAULTS)
    monkeypatch.setattr(SC, "settings", lambda: dict(st))
    monkeypatch.setattr(SC, "save_settings", lambda ch: st.update(ch) or dict(st))
    got = []
    monkeypatch.setattr(EV, "publish", lambda kind, data=None: got.append((kind, data)))
    return st, got


def test_only_new_hits_today_and_one_toast_per_scan(env):
    st, got = env
    t = AL.on_scan(1, [h("RELIANCE"), h("TCS", 9, "bear"), h("INFY", 1001)], FL, now=at(10, 25), plan=lambda s, b: {"entry": 2950})
    assert t["title"] == "Intraday 10:25 · 3 new" and len(got) == 1 and got[0][0] == "new_hits"
    assert t["lines"][0] == "▲ RELIANCE · Bullish breakout · buy above ₹2,950.00"
    assert t["lines"][1] == "▼ TCS · Bearish breakdown · sell below ₹2,950.00" and "My screener" in t["lines"][2]
    assert AL.on_scan(2, [h("RELIANCE"), h("TCS", 9, "bear")], FL, now=at(10, 30)) is None     # still there: no new toast
    t2 = AL.on_scan(3, [h("RELIANCE"), h("HDFCBANK")], FL, now=at(10, 35))
    assert t2["title"] == "Intraday 10:35 · 1 new" and t2["symbols"] == ["HDFCBANK"]
    assert [a["symbol"] for a in AL.today(now=at(11, 0))][:1] == ["HDFCBANK"] and len(AL.today(now=at(11, 0))) == 4


def test_four_lines_then_plus_more():
    g = AL.group("10:25", [{"symbol": f"S{i}", "line": f"line {i}"} for i in range(7)])
    assert g["lines"] == ["line 0", "line 1", "line 2", "line 3"] and g["more"] == "+3 more" and g["title"] == "Intraday 10:25 · 7 new"
    assert AL.group("10:25", [{"symbol": "A", "line": "x"}])["more"] == ""


def test_the_settings_choose_what_pops_up(env):
    st, got = env
    st.update(notify_side="short")
    assert AL.on_scan(1, [h("A")], FL, now=at(10, 25)) is None
    st.update(notify_side="both", notify_filters=[9])
    assert AL.on_scan(2, [h("B")], FL, now=at(10, 30)) is None
    st.update(notify_filters=[0])                                           # every filter unticked: nothing at all
    assert AL.on_scan(2, [h("B"), h("B", 9)], FL, now=at(10, 30)) is None and AL.today(now=at(10, 31)) == []
    st.update(notify_filters=[], notify_min_families=2)                     # counted from the scan's own hits
    assert AL.on_scan(3, [h("C", 5), h("C", 6)], FL, now=at(10, 35)) is None                     # two filters, one family
    assert set(AL.on_scan(4, [h("D", 4), h("D", 5)], FL, now=at(10, 40))["symbols"]) == {"D"}    # two families
    st.update(notify_min_families=0)
    assert AL.on_scan(5, [h("E", suspect="broker and Yahoo apart")], FL, now=at(10, 45)) is None
    st.update(notify_skip_suspect=False)
    assert AL.on_scan(6, [h("F", suspect="x")], FL, now=at(10, 50))["symbols"] == ["F"]


def test_muted_off_or_scanning_off_means_nothing(env):
    st, got = env
    AL.mute_today(now=at(10, 0))
    assert AL.on_scan(1, [h("A")], FL, now=at(10, 25)) is None
    assert AL.on_scan(2, [h("A")], FL, now=dt.datetime(2026, 12, 23, 10, 25, tzinfo=M.IST)) is not None   # muted for that day only
    st.update(intraday_on=False)
    assert AL.on_scan(3, [h("B")], FL, now=dt.datetime(2026, 12, 23, 10, 30, tzinfo=M.IST)) is None
    st.update(intraday_on=True, notify_on=False)
    assert AL.on_scan(4, [h("C")], FL, now=dt.datetime(2026, 12, 23, 10, 35, tzinfo=M.IST)) is None


def test_after_the_cutoff_hits_are_info_only(env):
    t = AL.on_scan(1, [h("A")], FL, now=at(15, 20))
    assert t["info_only"] and t["lines"][0].endswith("· info only")


def test_yesterdays_alerts_are_cleared(env):
    AL.on_scan(1, [h("A")], FL, now=dt.datetime(2026, 12, 21, 10, 25, tzinfo=M.IST))
    AL.on_scan(2, [h("B")], FL, now=at(10, 25))
    assert [a["symbol"] for a in AL.today(now=at(11, 0))] == ["B"]


def test_the_installer_shortcut_carries_the_app_user_model_id():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    iss = (root / "packaging" / "panchasutra.iss").read_text(encoding="utf-8")
    assert 'AppUserModelID: "Kaalvakra.Panchasutra"' in iss
    assert "Kaalvakra.Panchasutra" in (root / "flutter_app" / "windows" / "runner" / "main.cpp").read_text(encoding="utf-8")
    assert "Kaalvakra.Panchasutra" in (root / "flutter_app" / "lib" / "alerts.dart").read_text(encoding="utf-8")


def test_info_only_follows_your_own_paper_cutoff(env, monkeypatch):
    from ps import paper as PAPER
    monkeypatch.setattr(PAPER, "settings", lambda: {"intraday_cutoff": "14:30"})
    assert AL.on_scan(1, [h("A")], FL, now=at(14, 25))["info_only"] is False
    assert AL.on_scan(2, [h("B")], FL, now=at(14, 35))["info_only"] is True
