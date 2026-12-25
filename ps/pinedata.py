"""Prices a script may read besides its own candles: Nifty's and the stock's daily ones.

    nifty.close, nifty.change          Nifty's latest close at this candle, and its change today in %
    nifty.sma(n), nifty.ema(n), nifty.roc(n)     on Nifty's daily closes
    daily.open / high / low / close    the stock's day before this candle's
    daily.sma(n), daily.ema(n)         on its daily closes up to that day
    daily.narrowest(n)                 that day's range was the smallest of the last n days

These names are this app's own, not TradingView's. On a daily chart nifty.* are the candle's own day; on an intraday chart
the averages are those of the day before, because today's close is not known yet. Nothing later than the candle is ever
read. A price that is not stored is na, and the script gets a warning that says so."""
import numpy as np
import pandas as pd

from sm import market as M

NAMES = {"nifty.close", "nifty.change", "daily.open", "daily.high", "daily.low", "daily.close"}
CALLS = ("nifty.sma", "nifty.ema", "nifty.roc", "daily.sma", "daily.ema", "daily.narrowest")
_IST = 19800


def _days(ix):
    """Each candle's India date, in days since 1970."""
    ix = ix.tz_localize(M.IST) if ix.tz is None else ix
    return ((ix.tz_convert("UTC").tz_localize(None).values.astype("datetime64[s]").astype("int64") + _IST) // 86400).astype("int64")


def _daily(sym):
    from lab import bars as B
    return B.load(sym, "1d")


def _nifty5():
    from lab import live as LV
    return LV.bars("NIFTY", "5m")


class Data:
    """What one run can read. Everything is loaded when a script first asks for it."""

    def __init__(self, sym, tf, minutes=None, daily=_daily, nifty5=_nifty5):
        self.sym, self.tf, self.intraday, self.minutes = sym, tf, tf not in ("1d", "1wk", "1mo", ""), minutes or 0
        self._load, self._n5 = daily, nifty5
        self.times, self._frames, self._cols, self.missing = [], {}, {}, set()

    def over(self, times):
        """The same prices for another run's candles (the test over all stocks loads Nifty once)."""
        self.times, self._cols = list(times), {}
        return self

    def stock(self, sym):
        self.sym = sym
        self._frames.pop("daily", None)
        return self

    def _frame(self, who):
        if who not in self._frames:
            try:
                d = self._load("NIFTY" if who == "nifty" else self.sym)
                if d is not None:
                    d = d.dropna(subset=["open", "high", "low", "close"])
                    d = d[~d.index.duplicated(keep="last")].sort_index()
            except Exception:
                d = None
            self._frames[who] = d if d is not None and len(d) else None
        return self._frames[who]

    def _at(self, who, values, today):
        """`values` (one per daily candle) at each of the run's candles: of its own day, or of the day before."""
        have = _days(self._frame(who).index)
        want = np.array([(int(t) + _IST) // 86400 for t in self.times], dtype="int64")
        k = np.searchsorted(have, want, side="right" if today else "left") - 1
        v = np.asarray(values, float)
        return [None if j < 0 or v[j] != v[j] else float(v[j]) for j in k]

    def _nifty_now(self):
        """Nifty's last finished 5-minute close at the end of each intraday candle."""
        d = self._n5()
        if d is None or not len(d):
            raise LookupError
        ix = d.index.tz_localize(M.IST) if d.index.tz is None else d.index
        ends = ix.tz_convert("UTC").tz_localize(None).values.astype("datetime64[s]").astype("int64") + 300
        want = np.array([int(t) + self.minutes * 60 for t in self.times], dtype="int64")
        k = np.searchsorted(ends, want, side="right") - 1
        c = d["close"].to_numpy(dtype=float)
        # a price of another day is not Nifty's price now
        return [float(c[j]) if j >= 0 and (ends[j] - 1 + _IST) // 86400 == (w - 1 + _IST) // 86400 else None for j, w in zip(k, want)]

    def column(self, name, n=None):
        """One name (or call with its length) as a value for every candle; na all through when the prices are not stored."""
        key = (name, n)
        if key not in self._cols:
            try:
                self._cols[key] = self._make(name, n)
            except Exception:
                self.missing.add(name.split(".")[0])
                self._cols[key] = [None] * len(self.times)
        return self._cols[key]

    def _make(self, name, n):
        who, what = name.split(".")
        if name in ("nifty.close", "nifty.change") and self.intraday:
            now = self._nifty_now()
            if what == "close":
                return now
            before = self._at("nifty", self._frame("nifty")["close"], False)
            return [None if a is None or not b else (a / b - 1) * 100 for a, b in zip(now, before)]
        d = self._frame(who)
        if d is None:
            raise LookupError
        c = d["close"]
        if what in ("open", "high", "low", "close"):
            v = d[what]
        elif what == "change":
            v = c.pct_change() * 100
        elif what == "sma":
            v = c.rolling(n).mean()
        elif what == "ema":
            v = c.ewm(span=n, adjust=False).mean()
        elif what == "roc":
            v = c.pct_change(n) * 100
        else:
            r = d["high"] - d["low"]
            v = pd.Series(np.where(r.rolling(n).min().isna(), np.nan, r <= r.rolling(n).min()), index=d.index)
        return self._at(who, v, who == "nifty" and not self.intraday)

    def value(self, name, i, n=None):
        return self.column(name, n)[i]
