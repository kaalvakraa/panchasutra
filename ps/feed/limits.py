"""Every broker's published limits, in one place, each with its source and the date it was checked.

A value marked verified=False could not be read on the broker's own page when it was last checked (the page needs
JavaScript, or says nothing about it); the app then uses the safer reading and says so in Connectors.

stream_symbols:   most symbols the broker lets one user stream, across all of that user's connections
connections:      most stream connections at once
per_connection:   most symbols on one connection
per_subscribe:    most symbols in one subscribe message
connect_per_min:  most connection attempts per minute
rest_per_s / rest_per_min / rest_per_day: data REST requests
quote_batch:      symbols per quote request"""

CHECKED = "2026-12-20"

LIMITS = {
    "fyers": {
        "standard": dict(stream_symbols=100, connections=1, per_connection=100, rest_per_s=5, rest_per_min=50, rest_per_day=5000,
                         quote_batch=50, minute_breaches_block=3, verified=True,
                         source="https://fyers.in/api-docs/v3/getting-started/plans-and-limits/",
                         note="Symbol cap counts across all connections; a subscription over it is refused. One Data Socket "
                              "connection at a time. Over the per-minute limit more than 3 times in a day blocks the user for the day."),
        "prime": dict(stream_symbols=5000, connections=1, per_connection=5000, rest_per_s=10, rest_per_min=500, rest_per_day=500000,
                      quote_batch=1000, minute_breaches_block=3, verified=True,
                      source="https://fyers.in/api-docs/v3/getting-started/plans-and-limits/"),
    },
    "angel": {
        # The SmartAPI team's forum answer: "maximum 3 parallel sessions are allowed and 1000 token as well". It does not say
        # whether 1000 is per session or per client code, so the app opens one session and streams at most 1000.
        "default": dict(stream_symbols=1000, connections=1, per_connection=1000, rest_per_s=3, rest_per_min=180, rest_per_day=100000, rest_long=(5000, 3600),
                        quote_batch=50, verified=False,
                        source="https://smartapi.angelone.in/smartapi/forum/post/16121",
                        note="1000 tokens; up to 3 sessions per client code. Per-session or per-user is not stated, so one session is used."),
    },
    "upstox": {
        "default": dict(stream_symbols=5000, connections=2, per_connection=5000, mode_caps={"ltpc": 5000, "full": 2000,
                        "ltpc+full": (2000, 1500)}, rest_per_s=25, rest_per_min=250, rest_per_day=100000, rest_long=(2000, 1800), quote_batch=500, verified=True,
                        source="https://upstox.com/developer/api-documentation/v3/get-market-data-feed",
                        note="LTPC alone 5,000 keys; combined with other modes 2,000. Full alone 2,000, combined 1,500. Plus: 5 connections."),
        "plus": dict(stream_symbols=5000, connections=5, per_connection=5000, rest_per_s=25, rest_per_min=250, rest_per_day=100000, rest_long=(2000, 1800),
                     quote_batch=500, verified=True, source="https://upstox.com/developer/api-documentation/v3/get-market-data-feed"),
    },
    "zerodha": {
        "default": dict(stream_symbols=9000, connections=3, per_connection=3000, rest_per_s=1, rest_per_min=60, rest_per_day=50000,
                        quote_batch=500, verified=True, source="https://kite.trade/docs/connect/v3/websocket/",
                        note="3 WebSocket connections per API key, 3,000 instruments each. Market data needs a paid Kite Connect plan."),
    },
    "dhan": {
        "default": dict(stream_symbols=25000, connections=5, per_connection=5000, per_subscribe=100, connect_per_min=10, rest_per_s=1,
                        rest_per_min=60, rest_per_day=100000, quote_batch=1000, verified=False, tick_by_tick=False,
                        source="https://dhanhq.co/docs/v2/live-market-feed/",
                        note="Needs the Data API subscription (Rs 499 a month plus tax). Not tick by tick. Page did not render when checked."),
    },
    "kotak": {
        # Kotak's support page gives 200 scrips per subscribe request and no total; the app keeps to 200 in all.
        "default": dict(stream_symbols=200, connections=1, per_connection=200, per_subscribe=200, rest_per_s=2, rest_per_min=100,
                        rest_per_day=50000, quote_batch=50, verified=False,
                        source="https://www.kotakneo.com/support/what-is-the-maximum-number-of-scrips-which-can-be-subscribed-to-in-a-websocket-simultaneously/",
                        note="200 scrips per subscribe request; total not published, so 200 is used."),
    },
    "groww": {
        # GrowwFeed: "up to 1000 instruments at a time". Its wire protocol is not published, so the app polls instead.
        "default": dict(stream_symbols=0, connections=0, per_connection=0, published_stream_symbols=1000, rest_per_s=5, rest_per_min=100,
                        rest_per_day=50000, quote_batch=50, verified=True,
                        source="https://groww.in/trade-api/docs/python-sdk/feed",
                        note="The feed is only reachable through Groww's Python SDK; its protocol is not published. Polled, not streamed."),
    },
    "iifl": {
        # From IIFL's BridgePy SDK and a third-party guide; developers.iiflcapital.com needs JavaScript and could not be read.
        "default": dict(stream_symbols=6000, connections=1, per_connection=6000, per_subscribe=1024, rest_per_s=10, rest_per_min=500,
                        rest_per_day=100000, quote_batch=50, verified=False, static_ip=True,
                        source="https://developers.iiflcapital.com/",
                        note="About 6,000 topics per client and at most 1,024 per SUBSCRIBE (sent in batches of 150). Quotes and history "
                             "reported at about 10 requests a second each; paced at 8. Calls from an IP that is not registered are refused."),
    },
    "fivepaisa": {"default": dict(stream_symbols=500, connections=1, per_connection=500, rest_per_s=1, rest_per_min=60, rest_per_day=20000,
                               quote_batch=50, verified=False, source="https://www.5paisa.com/developerapi", note="Stream cap not published; 500 used.")},
    "mstock": {"default": dict(stream_symbols=500, connections=1, per_connection=500, rest_per_s=1, rest_per_min=60, rest_per_day=20000,
                               quote_batch=50, verified=False, source="https://tradingapi.mstock.com/", note="Stream cap not published; 500 used.")},
    "shoonya": {"default": dict(stream_symbols=500, connections=1, per_connection=500, rest_per_s=2, rest_per_min=100, rest_per_day=20000,
                                quote_batch=1, verified=False, source="https://shoonya.com/api-documentation", note="Stream cap not published; 500 used.")},
    "flattrade": {"default": dict(stream_symbols=500, connections=1, per_connection=500, rest_per_s=2, rest_per_min=100, rest_per_day=20000,
                                  quote_batch=1, verified=False, source="https://pi.flattrade.in/docs", note="Stream cap not published; 500 used.")},
    "paytm": {"default": dict(stream_symbols=0, connections=0, per_connection=0, rest_per_s=1, rest_per_min=60, rest_per_day=20000,
                              quote_batch=50, verified=False, source="https://developer.paytmmoney.com/", note="History only.")},
}

for _b in LIMITS.values():
    for _p in _b.values():
        _p.setdefault("checked", CHECKED)


def limit(broker, plan=None):
    """The limits of one broker and plan (its first plan when `plan` is not known)."""
    plans = LIMITS.get(broker) or {}
    if not plans:
        return {}
    return dict(plans.get(plan) or next(iter(plans.values())))


def stream_cap(broker, plan=None, fill=0.95):
    """How many symbols the app puts on this broker's streams: 95% of the cap, never more."""
    lim = limit(broker, plan)
    return int((lim.get("stream_symbols") or 0) * fill)
