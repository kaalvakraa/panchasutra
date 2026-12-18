import numpy as np
import pandas as pd

from sm import market as M


def walk(n, freq="1D", start="2024-01-01", seed=0, drift=0.0, base=100.0, intraday=False):
    rng = np.random.default_rng(seed)
    if intraday:
        days = pd.bdate_range("2026-11-02", periods=max(1, n // 75 + 1))
        idx = []
        for d in days:
            idx += list(pd.date_range(d + pd.Timedelta("9h15min"), periods=75, freq="5min"))
        idx = pd.DatetimeIndex(idx[:n]).tz_localize(M.IST)
    else:
        idx = pd.bdate_range(start, periods=n)
    r = rng.normal(drift, 0.01, n)
    close = base * np.exp(np.cumsum(r))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) * (1 + rng.uniform(0, 0.01, n))
    low = np.minimum(open_, close) * (1 - rng.uniform(0, 0.01, n))
    vol = rng.integers(1000, 5000, n).astype(float)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": vol}, index=idx)
