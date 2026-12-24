"""Offline charts for the stock window: /api/sm/chart answers from the stored bars (5-minute for intraday timeframes,
daily otherwise), with the same smart-money read the real route adds, so the page draws its chart and overlays."""
def apply():
    from sm import feed as F
    from sx import smc
    from lab import charttf as TF
    from ps import data as D

    def chart(sym, tf="5m"):
        tf = TF.norm(tf)
        df = D._load(sym, "1d" if tf in ("1d", "1wk", "1mo") else "5m")
        df = df.iloc[-400:]
        rd = smc.read(df, TF.smc_window(tf)) if len(df) >= 30 else None
        last = float(df["close"].iloc[-1])
        return {"sym": sym, "tf": tf, "ltp": last, "prev": float(df["close"].iloc[-2]), "candles": TF.candles(df), "read": rd,
                "source": {"tag": "live", "label": "Live", "every": 1, "broker": True}}
    F.chart = chart
