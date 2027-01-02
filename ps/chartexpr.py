"""Chartink's whole scan language (and the same conditions written the way other screeners write them), read and worked out.

A condition is a comparison of two calculations; calculations use + - * /, brackets, numbers and terms. A term is
[candles ago] [timeframe] name(settings): "latest close", "[-1] 1 hour ichimoku cloud top( 9 , 26 , 52 )",
"2 weeks ago ema( weekly rsi( 14 ) , 9 )", "latest count( 10 , 1 where latest close > latest open )".

ps/userfilters.py turns the simple conditions into editable rows. The rest are kept as they were written and worked out
here from the stock's candles. A value that cannot be worked out (not enough candles) makes the condition unknown, never
true."""
import math
import re

import numpy as np

from . import engine as E
from . import indicators as I


class ChartinkError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ words
TF_WORDS = {"latest": "d", "daily": "d", "weekly": "w", "monthly": "mo", "quarterly": "x:q", "yearly": "x:y", "ttm": "x:y", "hourly": "h1"}
MINUTES = {1: "m1", 3: "m3", 5: "m5", 10: "m10", 15: "m15", 30: "m30", 60: "h1"}
PERIODS = {"day": "d", "week": "w", "month": "mo", "quarter": "x:q", "year": "x:y", "yr": "x:y", "qtr": "x:q", "candle": None}
# company figures NSE gives no dependable numbers for
NOT_KEPT = ("book value", "price to book", "dividend", "debt", "roe", "roce", "return on", "promoter", "public holding", "fii", "dii", "reserves", "operating profit",
            "operating margin", "ebitda", "cash flow", "face value", "current ratio", "interest coverage", "total assets", "liabilit", "peg")
CMP = [("crossed above", "crosses_above"), ("crosses above", "crosses_above"), ("cross above", "crosses_above"), ("crossed below", "crosses_below"),
       ("crosses below", "crosses_below"), ("cross below", "crosses_below"), ("greater than or equal to", ">="), ("less than or equal to", "<="),
       ("greater than equal to", ">="), ("less than equal to", "<="), ("greater than", ">"), ("less than", "<"), ("not equal to", "!="),
       ("equals", "=="), ("equal to", "=="), (">=", ">="), ("<=", "<="), ("!=", "!="), ("<>", "!="), ("==", "=="), (">", ">"), ("<", "<"), ("=", "==")]

# name -> (kind, [default settings], takes a price or series first)
NAMES = {}


def _name(kind, words, defaults=(), series=False):
    for w in words.split("|"):
        NAMES[w] = (kind, list(defaults), series)


for _k in ("open", "high", "low", "close", "volume", "vwap"):
    _name(_k, _k)
_name("sma", "sma|simple moving average|avg|average", [20], True)
_name("ema", "ema|exponential moving average", [20], True)
_name("wma", "wma|weighted moving average", [20], True)
_name("dema", "dema|double ema", [20], True)
_name("tema", "tema|triple ema", [20], True)
_name("hma", "hma|hull moving average", [20], True)
_name("vwma", "vwma|volume weighted moving average", [20], True)
_name("smma", "smma|rma|wilders moving average|wilder moving average", [14], True)
_name("tma", "tma|triangular moving average", [20], True)
_name("rsi", "rsi|relative strength index", [14], True)
_name("stddev", "standard deviation|stddev|std dev", [20], True)
_name("linreg", "linear regression|linreg|lsma", [14], True)
_name("momentum", "momentum", [10], True)
_name("roc", "roc|rate of change", [10], True)
_name("max", "max|highest", [20], True)
_name("min", "min|lowest", [20], True)
_name("sum", "sum", [20], True)
_name("atr", "atr", [14])
_name("atre", "average true range|avg true range", [14])          # Chartink's: an exponential average of the true range
_name("trange", "true range", [])
_name("adx", "adx", [14])
_name("pdi", "adx di positive|di positive|plus di|+di", [14])
_name("mdi", "adx di negative|di negative|minus di|-di", [14])
_name("macd", "macd line|macd", [26, 12, 9])
_name("macds", "macd signal", [26, 12, 9])
_name("macdh", "macd histogram", [26, 12, 9])
_name("bbu", "upper bollinger band|bollinger band upper|upper bollinger", [20, 2])
_name("bbm", "middle bollinger band|bollinger band middle|middle bollinger", [20, 2])
_name("bbl", "lower bollinger band|bollinger band lower|lower bollinger", [20, 2])
_name("supertrend", "supertrend|super trend", [7, 3])
_name("stochk", "slow stochastic %k|stochastic %k|slow stochastic k|stochastic k", [14, 3])
_name("stochd", "slow stochastic %d|stochastic %d|slow stochastic d|stochastic d", [14, 3])
_name("fstochk", "fast stochastic %k|fast stochastic k", [14, 3])
_name("fstochd", "fast stochastic %d|fast stochastic d", [14, 3])
_name("stochrsik", "stochrsi %k|stoch rsi %k|stochastic rsi %k", [14, 14, 3, 3])
_name("stochrsir", "stoch rsi|stochrsi|stochastic rsi", [14, 14, 1, 1])          # Chartink's plain one is not smoothed
_name("stochrsid", "stochrsi %d|stoch rsi %d|stochastic rsi %d", [14, 14, 3, 3])
_name("cci", "cci|commodity channel index", [20])
_name("mfi", "mfi|money flow index", [14])
_name("willr", "williams %r|williams r", [14])
_name("obv", "obv|on balance volume", [])
_name("adl", "accumulation distribution|adl", [])
_name("vpt", "volume price trend|vpt", [])
_name("cmf", "chaikin money flow|cmf", [20])
_name("cmo", "chande momentum oscillator|cmo", [14])
_name("trix", "trix", [15])
_name("tsi", "true strength index|tsi", [25, 13])
_name("uo", "ultimate oscillator", [7, 14, 28])
_name("ao", "awesome oscillator", [])
_name("ppo", "ppo|percentage price oscillator", [26, 12, 9])
_name("aroonup", "aroon up", [14])
_name("aroondown", "aroon down", [14])
_name("aroonosc", "aroon oscillator", [14])
_name("psar", "parabolic sar|psar|sar", [0.02, 0.02, 0.2])
for _w, _k in (("ichimoku conversion line|ichimoku tenkan sen|tenkan sen|ichimoku conversion", "ichi_conv"), ("ichimoku base line|ichimoku kijun sen|kijun sen|ichimoku base", "ichi_base"),
               ("ichimoku span a|ichimoku leading span a|senkou span a", "ichi_a"), ("ichimoku span b|ichimoku leading span b|senkou span b", "ichi_b"),
               ("ichimoku cloud top", "ichi_top"), ("ichimoku cloud bottom", "ichi_bottom"), ("ichimoku lagging span|ichimoku chikou span|chikou span", "ichi_lag")):
    _name(_k, _w, [9, 26, 52])
for _k in ("open", "high", "low", "close"):
    _name(f"ha_{_k}", f"ha-{_k}|ha {_k}|heikin ashi {_k}|heikinashi {_k}")
for _w, _k in (("pivot point|pivot", "pp"), ("pivot r1|r1", "r1"), ("pivot r2|r2", "r2"), ("pivot r3|r3", "r3"), ("pivot s1|s1", "s1"), ("pivot s2|s2", "s2"), ("pivot s3|s3", "s3"),
               ("camarilla r3", "cam_r3"), ("camarilla r4", "cam_r4"), ("camarilla s3", "cam_s3"), ("camarilla s4", "cam_s4"),
               ("central pivot range top|cpr top|top central pivot", "cpr_top"), ("central pivot range bottom|cpr bottom|bottom central pivot", "cpr_bottom")):
    _name(_k, _w)
_name("donch_u", "donchian upper|upper donchian channel|donchian channel upper", [20])
_name("donch_l", "donchian lower|lower donchian channel|donchian channel lower", [20])
_name("kelt_u", "upper keltner channel|keltner channel upper|keltner upper", [20, 2])
_name("kelt_m", "middle keltner channel|keltner channel middle|keltner middle", [20, 2])
_name("kelt_l", "lower keltner channel|keltner channel lower|keltner lower", [20, 2])
for _f in ("abs", "sqrt", "round", "ceil", "floor", "log"):
    _name("math_" + _f, _f)
_name("math_sqrt", "square root")
_name("greatest", "greatest")
_name("least", "least")
_name("count", "count")
_name("countstreak", "countstreak|count streak")
_name("change", "change %|% change|percent change|%change|day change %")
for _k, _w in (("f_mcap", "market cap|market capitalization|market capitalisation|mcap"), ("f_ffmcap", "free float market cap|ffmc"),
               ("f_pe", "pe ratio|pe|price to earning|price to earnings|price to earning ratio|price earnings ratio|stock pe"),
               ("f_sector_pe", "industry pe|sector pe|industry price to earning"), ("f_eps", "eps|earnings per share|earning per share|eps after extraordinary items basic|eps after extraordinary items diluted"),
               ("f_sales", "net sales|gross sales|sales|total income|revenue|turnover sales"), ("f_profit", "net profit / reported profit after tax|net profit after tax|net profit|profit after tax|pat"),
               ("f_pbt", "profit before tax|pbt"), ("f_sales_growth", "sales growth|revenue growth"), ("f_profit_growth", "profit growth|net profit growth"),
               ("f_margin", "net profit margin|npm"), ("f_delivery", "delivery percentage|delivery %|% delivery|delivery")):
    _name(_k, _w)
_PHRASES = sorted(NAMES, key=lambda w: -len(w.split()))

TOKEN = re.compile(r"\{[^}]*\}|\[\s*[=]?\s*-?\d+\s*\]|\d+\.\d+|\.\d+|\d+|>=|<=|!=|<>|==|&&|\|\||[+\-]di\b|[()<>=,*/+\-]|%[a-z]+|[a-z_][a-z0-9_]*(?:-(?:open|high|low|close))?%?|%")


def tokens(text):
    """[(token, start, end)] in small letters; "&&" and "||" are and / or."""
    low = text.lower()
    low = low.replace("\u2013", "-").replace("\u2212", "-").replace("\u2264", "<=").replace("\u2265", ">=").replace("\uff1e", ">").replace("\uff1c", "<")
    low = re.sub("[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", low)          # zero-width and direction marks a copy can carry
    out, at = [], 0
    for m in TOKEN.finditer(low):
        gap = low[at:m.start()].strip(" \t\r\n\u00a0;")
        if gap:
            raise ChartinkError(f"did not understand '{gap[:12]}' in the scan")
        at = m.end()
        t = m.group(0)
        t = re.sub(r"\s+", "", t) if t.startswith("[") else {"&&": "and", "||": "or"}.get(t, t)
        out.append((t, m.start(), m.end()))
    gap = low[at:].strip(" \t\r\n\u00a0;")
    if gap:
        raise ChartinkError(f"did not understand '{gap[:12]}' in the scan")
    return out


def number(x):
    return x is not None and re.fullmatch(r"\d+(\.\d+)?|\.\d+", x) is not None


# ------------------------------------------------------------------------------------------------ reading
class Parser:
    """Makes a tree of lists: ["num", v], ["term", tf, ago, kind, settings, series or None], ["+", a, b], ["neg", a],
    ["cmp", op, a, b], ["and", ...], ["or", ...]."""

    def __init__(self, text):
        self.src = text
        self.tk = [t for t in tokens(text) if not t[0].startswith("{")]
        self.i = 0

    def peek(self, k=0):
        return self.tk[self.i + k][0] if self.i + k < len(self.tk) else None

    def eat(self, v=None):
        x = self.peek()
        if x is None or v is not None and x != v:
            raise ChartinkError(f"expected '{v}' near '{self.near()}'" if v else "the scan ends too early")
        self.i += 1
        return x

    def phrase(self, words):
        ws = words.split()
        if [self.peek(k) for k in range(len(ws))] == ws:
            self.i += len(ws)
            return True
        return False

    def near(self):
        return " ".join(t for t, _, _ in self.tk[max(0, self.i - 3):self.i + 3])

    def span(self, a):
        """The text of the tokens a .. here, as it was written."""
        return re.sub(r"\s+", " ", self.src[self.tk[a][1]:self.tk[self.i - 1][2]]).strip()

    # conditions
    def boolean(self):
        parts = [self.both()]
        while self.peek() == "or":
            self.eat()
            parts.append(self.both())
        return parts[0] if len(parts) == 1 else ["or", *parts]

    def both(self):
        parts = [self.one()]
        while self.peek() == "and":
            self.eat()
            parts.append(self.one())
        return parts[0] if len(parts) == 1 else ["and", *parts]

    def one(self):
        start = self.i
        if self.peek() == "not":
            self.eat()
            return ["not", self.one()]
        if self.peek() == "(":                          # a bracket around conditions, not around a calculation
            self.eat()
            try:
                node = self.boolean()
                self.eat(")")
                if not self.after_value():
                    return node
            except ChartinkError:
                pass
            self.i = start
        return self.comparison()

    def after_value(self):
        x = self.peek()
        if x in ("+", "-", "*", "/"):
            return True
        save = self.i
        got = any(self.phrase(w) for w, _ in CMP)
        self.i = save
        return got

    def comparison(self):
        left = self.sum_()
        for words, op in CMP:
            if self.phrase(words):
                right = self.sum_()
                if left[0] == "num" and right[0] == "num":
                    raise ChartinkError("a condition compares two numbers")
                return ["cmp", op, left, right]
        raise ChartinkError(f"expected a comparison (>, <, crossed above, ...) near '{self.near()}'")

    # calculations
    def sum_(self):
        x = self.product()
        while self.peek() in ("+", "-"):
            op = self.eat()
            x = [op, x, self.product()]
        return x

    def product(self):
        x = self.unary()
        while self.peek() in ("*", "/"):
            op = self.eat()
            x = [op, x, self.unary()]
        return x

    def unary(self):
        if self.peek() == "-" and not self.phrase_ahead():
            self.eat()
            x = self.unary()
            return ["num", -x[1]] if x[0] == "num" else ["neg", x]
        if self.peek() == "+" and not self.phrase_ahead():
            self.eat()
        return self.primary()

    def phrase_ahead(self):
        return self.peek(1) == "di" or self.peek() in ("+di", "-di")

    def primary(self):
        x = self.peek()
        if x is None:
            raise ChartinkError("the scan ends too early")
        if x == "(":
            self.eat()
            node = self.sum_()
            self.eat(")")
            return node
        nxt = self.peek(1)
        unit = (nxt or "").rstrip("s")
        if number(x) and unit not in PERIODS and unit not in ("minute", "min", "hour"):
            self.eat()
            return ["num", float(x)]
        return self.term()

    def when(self):
        """(timeframe or None, candles ago) written before a name."""
        tf, ago = None, 0
        while True:
            x = self.peek()
            if x is None:
                break
            if x.startswith("["):
                n = int(x.strip("[]="))
                if n > 0:
                    raise ChartinkError("a screener can only look at the latest candle or earlier ones")
                ago += -n
                self.eat()
                continue
            unit = (self.peek(1) or "").rstrip("s")
            if number(x) and unit in PERIODS:
                if "." in x:
                    raise ChartinkError(f"'{x} {unit} ago' must be a whole number")
                n = int(float(self.eat()))
                self.eat()
                if self.peek() != "ago":
                    raise ChartinkError(f"expected 'ago' near '{self.near()}'")
                self.eat()
                if PERIODS[unit] == "x:y" and tf == "x:q":            # "quarterly ... 1 year ago": the same quarter a year before
                    ago += 4 * n
                else:
                    ago += n
                    tf = PERIODS[unit] or tf
                continue
            if number(x) and unit in ("minute", "min", "hour"):
                if "." in x:
                    raise ChartinkError(f"'{x} {unit}' must be a whole number")
                n = int(float(self.eat()))
                self.eat()
                mins = n * 60 if unit == "hour" else n
                if not 1 <= mins <= 720:
                    raise ChartinkError(f"{n} {unit} candles are not a time frame")
                tf = MINUTES.get(mins, f"x:{mins}m")
                if self.peek() == "ago":
                    self.eat()
                    ago, tf = ago + n, None
                continue
            if x in TF_WORDS:
                self.eat()
                if tf == "x:y" and TF_WORDS[x] == "x:q":
                    ago *= 4
                if tf is None or x != "latest":
                    tf = TF_WORDS[x]
                continue
            break
        return tf, ago

    def term(self):
        tf, ago = self.when()
        if self.peek() == "(":                          # "1 day ago ( latest high - latest low )": the whole of it, earlier
            self.eat()
            node = self.sum_()
            self.eat(")")
            return ["ago", ago, node]
        if number(self.peek()) and (self.peek(1) or "").rstrip("s") not in PERIODS:
            return ["num", float(self.eat())]
        for w in _PHRASES:
            if self.phrase(w):
                break
        else:
            left = " ".join(t for t, _, _ in self.tk[self.i:self.i + 4])
            data = next((f for f in NOT_KEPT if left.startswith(f)), None)
            if data:
                raise ChartinkError(f"'{left.split(' (')[0]}' is company data that NSE does not give dependably: market cap, PE, EPS, sales, profit and their growth are offered; remove that condition")
            raise ChartinkError(f"did not understand '{self.near()}'")
        kind, defaults, series = NAMES[w]
        tf = tf or "d"
        if kind in ("count", "countstreak"):
            self.eat("(")
            n = self.sum_()
            self.eat(",")
            if number(self.peek()) and self.peek(1) == "where":
                self.eat()
                self.eat()
            cond = self.boolean()
            self.eat(")")
            return ["term", tf, ago, kind, [n], cond]
        args = []
        if self.peek() == "(":
            self.eat("(")
            while self.peek() != ")":
                args.append(self.sum_())
                if self.peek() == ",":
                    self.eat()
                elif self.peek() != ")":
                    raise ChartinkError(f"expected ',' or ')' near '{self.near()}'")
            self.eat(")")
        if kind.startswith("math_") or kind in ("greatest", "least"):
            if not args:
                raise ChartinkError(f"{w}( ) needs a value")
            return ["term", tf, ago, kind, args, None]
        source = None
        if series:
            values = [a for a in args if a[0] != "num"]
            nums = [a for a in args if a[0] == "num"]
            if len(values) > 1:
                raise ChartinkError(f"{w}( ) takes one series and its length")
            source = values[0] if values else ["term", tf, 0, "high" if kind == "max" else "low" if kind == "min" else "close", [], None]
            args = nums
        if any(a[0] != "num" for a in args) or len(args) > len(defaults):
            raise ChartinkError(f"{w}( ) takes {len(defaults)} number{'s' if len(defaults) != 1 else ''} as settings")
        nums = [a[1] for a in args] + defaults[len(args):]
        for v, d in zip(nums, defaults):
            if not 0 < v <= 1000 or isinstance(d, int) and v != int(v) and kind not in ("supertrend", "bbu", "bbl", "bbm", "kelt_u", "kelt_m", "kelt_l"):
                raise ChartinkError(f"{w}( ): {v:g} is not a setting it can use")
        return ["term", tf, ago, kind, nums, source]


def read(text):
    """The tree of one condition (or group of them)."""
    p = Parser(text)
    try:
        tree = p.boolean()
    except RecursionError:
        raise ChartinkError("the scan has too many brackets inside each other") from None
    if p.peek() is not None:
        raise ChartinkError(f"could not read the scan from here: '{p.near()}'")
    return tree


_READ = {}


def compiled(text):
    tree = _READ.get(text)
    if tree is None:
        if len(_READ) > 500:
            _READ.clear()
        if len(_READ) > 400:
            _READ.clear()                              # texts are kept so that a scan of 2,500 stocks reads each once
        tree = _READ[text] = read(text)
    return tree


def uses_company_figures(text):
    def walk(n):
        if not isinstance(n, list) or not n:
            return False
        if n[0] == "term" and str(n[3]).startswith("f_"):
            return True
        return any(walk(x) for x in n[1:])
    return walk(compiled(text))


def needed(text):
    """The stored timeframes the condition is worked out from."""
    out = set()

    def walk(n):
        if not isinstance(n, list) or not n:
            return
        if n[0] == "term":
            out.add(_base(n[1]))
        for x in n[1:]:
            walk(x)
    walk(compiled(text))
    return out or {"d"}


def _base(tf):
    """The built table a timeframe comes from."""
    if not tf.startswith("x:"):
        return tf
    if tf in ("x:q", "x:y"):
        return "d"
    mins = int(tf[2:-1])
    return "h1" if mins % 60 == 0 else "m5" if mins % 5 == 0 else "m1"


# ------------------------------------------------------------------------------------------------ the indicators
def _arr(f, k):
    return f[k].to_numpy(dtype=float)


def _ema(x, n):
    return I._ema(x, int(n))


def _rma(x, n):
    return I._wilder(x, int(n))


def _sma(x, n):
    return I._roll(x, int(n), np.mean)


def _wma(x, n):
    return I._wma(x, int(n))


def _ma(kind, x, n, f=None):
    n = int(n)
    if kind == "sma":
        return _sma(x, n)
    if kind == "ema":
        return _ema(x, n)
    if kind == "wma":
        return _wma(x, n)
    if kind == "smma":
        return _rma(x, n)
    if kind == "dema":
        e = _ema(x, n)
        return 2 * e - _ema(e, n)
    if kind == "tema":
        e = _ema(x, n)
        e2 = _ema(e, n)
        return 3 * e - 3 * e2 + _ema(e2, n)
    if kind == "hma":
        return _wma(2 * _wma(x, max(1, n // 2)) - _wma(x, n), max(1, int(round(math.sqrt(n)))))
    if kind == "tma":
        return _sma(_sma(x, (n + 1) // 2), n // 2 + 1)
    v = _arr(f, "volume")
    return I._roll(x * v, n, np.sum) / I._roll(v, n, np.sum)          # vwma


def _series_fn(kind, x, nums, f):
    """A function of a series, over the whole of it."""
    n = int(nums[0])
    with np.errstate(divide="ignore", invalid="ignore"):
        if kind in ("sma", "ema", "wma", "dema", "tema", "hma", "smma", "tma", "vwma"):
            return _ma(kind, x, n, f)
        if kind == "rsi":
            return I._rsi(x, n)
        if kind == "stddev":
            return I._roll(x, n, np.std)
        if kind in ("max", "min", "sum"):
            return I._roll(x, n, {"max": np.max, "min": np.min, "sum": np.sum}[kind])
        if kind == "momentum":
            return x - I._shift(x, n)
        if kind == "roc":
            p = I._shift(x, n)
            return 100 * (x - p) / np.where(p == 0, np.nan, p)
        k = np.arange(n, dtype=float)                                  # linreg: the line's value at the newest point
        out = np.full(len(x), np.nan)
        if len(x) >= n and n > 1:
            w = I._sw(x, n)
            slope = ((w - w.mean(axis=1, keepdims=True)) * (k - k.mean())).sum(axis=1) / ((k - k.mean()) ** 2).sum()
            out[n - 1:] = w.mean(axis=1) + slope * (n - 1 - k.mean())
        return out


def _ha(f):
    o, h, l, c = (_arr(f, k) for k in ("open", "high", "low", "close"))
    hc = (o + h + l + c) / 4
    ho = np.empty_like(hc)
    for i in range(len(hc)):
        ho[i] = (o[0] + c[0]) / 2 if i == 0 else (ho[i - 1] + hc[i - 1]) / 2
    return {"open": ho, "high": np.maximum.reduce([h, ho, hc]), "low": np.minimum.reduce([l, ho, hc]), "close": hc}


def _psar(h, l, start, step, top):
    """Wilder's Parabolic SAR without the rule that holds it back inside the two candles before: Chartink's lists agree with that
    reading on 91% of the stocks (with the rule, 87%), checked on 505 stocks."""
    out = np.full(len(h), np.nan)
    if len(h) < 2:
        return out
    up, sar, ep, af = True, l[0], h[0], start
    for i in range(1, len(h)):
        sar = sar + af * (ep - sar)
        if up:
            if l[i] < sar:
                up, sar, ep, af = False, ep, l[i], start
            elif h[i] > ep:
                ep, af = h[i], min(af + step, top)
        else:
            if h[i] > sar:
                up, sar, ep, af = True, ep, h[i], start
            elif l[i] < ep:
                ep, af = l[i], min(af + step, top)
        out[i] = sar
    return out


def indicator(kind, nums, f):
    """One indicator on the candles of `f`, the whole series."""
    o, h, l, c, v = (_arr(f, k) for k in ("open", "high", "low", "close", "volume"))
    mx, mn = np.max, np.min
    roll, shift = I._roll, I._shift
    with np.errstate(divide="ignore", invalid="ignore"):
        safe = lambda a: np.where(a == 0, np.nan, a)
        if kind in ("open", "high", "low", "close", "volume"):
            return _arr(f, kind)
        if kind == "vwap":
            return _arr(f, "vwap") if "vwap" in f else (h + l + c) / 3
        if kind.startswith("ha_"):
            return _ha(f)[kind[3:]]
        if kind == "trange":
            return I._tr(h, l, c)
        if kind == "atre":
            pc = shift(c, 1)
            return _ema(np.fmax(np.fmax(h - l, np.abs(h - pc)), np.abs(l - pc)), nums[0])
        if kind in ("atr", "adx", "pdi", "mdi", "cci", "mfi", "willr", "obv"):
            col = "obv" if kind == "obv" else f"{kind}_{int(nums[0])}"
            return I.param_column(col, f)
        if kind in ("macd", "macds", "macdh", "ppo"):
            fast, slow = sorted((int(nums[0]), int(nums[1])))
            m = _ema(c, fast) - _ema(c, slow)
            if kind == "ppo":
                return 100 * m / _ema(c, slow)
            s = I._ewm(m, 2 / (int(nums[2]) + 1), int(nums[2]))
            return m if kind == "macd" else s if kind == "macds" else m - s
        if kind in ("bbu", "bbm", "bbl"):
            m = _sma(c, nums[0])
            sd = roll(c, int(nums[0]), np.std)
            return m if kind == "bbm" else m + nums[1] * sd if kind == "bbu" else m - nums[1] * sd
        if kind == "supertrend":
            return I._supertrend(h, l, c, int(nums[0]), float(nums[1]))
        if kind in ("stochk", "stochd", "fstochk", "fstochd"):
            n, k = int(nums[0]), int(nums[1])
            raw = 100 * (c - roll(l, n, mn)) / safe(roll(h, n, mx) - roll(l, n, mn))
            if kind == "fstochk":
                return raw
            if kind == "fstochd":
                return roll(raw, k, np.mean)
            slow = roll(raw, k, np.mean)
            return slow if kind == "stochk" else roll(slow, k, np.mean)
        if kind in ("stochrsik", "stochrsid", "stochrsir"):
            rn, sn, k, d = (int(x) for x in nums)
            r = I._rsi(c, rn)
            raw = 100 * (r - roll(r, sn, mn)) / safe(roll(r, sn, mx) - roll(r, sn, mn))
            kk = roll(raw, k, np.mean)
            return roll(kk, d, np.mean) if kind == "stochrsid" else kk
        if kind in ("aroonup", "aroondown", "aroonosc"):
            n = int(nums[0])
            up, dn = np.full(len(c), np.nan), np.full(len(c), np.nan)
            if len(c) > n:
                up[n:] = 100 * (np.argmax(I._sw(h, n + 1)[:, ::-1] == I._sw(h, n + 1).max(axis=1, keepdims=True), axis=1) * -1 + n) / n
                dn[n:] = 100 * (np.argmax(I._sw(l, n + 1)[:, ::-1] == I._sw(l, n + 1).min(axis=1, keepdims=True), axis=1) * -1 + n) / n
            return up if kind == "aroonup" else dn if kind == "aroondown" else up - dn
        if kind == "psar":
            return _psar(h, l, *[float(x) for x in nums])
        if kind.startswith("ichi_"):
            a, b, d = (int(x) for x in nums)
            conv = (roll(h, a, mx) + roll(l, a, mn)) / 2
            base = (roll(h, b, mx) + roll(l, b, mn)) / 2
            if kind == "ichi_conv":
                return conv
            if kind == "ichi_base":
                return base
            if kind == "ichi_lag":
                return c
            sa = shift((conv + base) / 2, b)
            sb = shift((roll(h, d, mx) + roll(l, d, mn)) / 2, b)
            gap = np.isnan(sa) | np.isnan(sb)
            return sa if kind == "ichi_a" else sb if kind == "ichi_b" else np.where(gap, np.nan, np.fmax(sa, sb) if kind == "ichi_top" else np.fmin(sa, sb))
        if kind in ("pp", "r1", "r2", "r3", "s1", "s2", "s3", "cam_r3", "cam_r4", "cam_s3", "cam_s4", "cpr_top", "cpr_bottom"):
            ph, pl, pc = shift(h, 1), shift(l, 1), shift(c, 1)             # from the candle before
            p, r = (ph + pl + pc) / 3, ph - pl
            mid = (ph + pl) / 2
            return {"pp": p, "r1": 2 * p - pl, "s1": 2 * p - ph, "r2": p + r, "s2": p - r, "r3": ph + 2 * (p - pl), "s3": pl - 2 * (ph - p),
                    "cam_r3": pc + r * 1.1 / 4, "cam_r4": pc + r * 1.1 / 2, "cam_s3": pc - r * 1.1 / 4, "cam_s4": pc - r * 1.1 / 2,
                    "cpr_top": np.maximum(mid, 2 * p - mid), "cpr_bottom": np.minimum(mid, 2 * p - mid)}[kind]
        if kind in ("donch_u", "donch_l"):
            return roll(h, int(nums[0]), mx) if kind == "donch_u" else roll(l, int(nums[0]), mn)
        if kind in ("kelt_u", "kelt_m", "kelt_l"):
            m = _ema(c, nums[0])
            a = I._wilder(I._tr(h, l, c), int(nums[0]))
            return m if kind == "kelt_m" else m + nums[1] * a if kind == "kelt_u" else m - nums[1] * a
        if kind in ("adl", "cmf"):
            mf = np.where(h == l, 0.0, ((c - l) - (h - c)) / safe(h - l)) * v
            return np.cumsum(np.nan_to_num(mf)) if kind == "adl" else roll(mf, int(nums[0]), np.sum) / safe(roll(v, int(nums[0]), np.sum))
        if kind == "vpt":
            return np.cumsum(np.nan_to_num(v * (c - shift(c, 1)) / safe(shift(c, 1))))
        if kind == "cmo":
            d = np.r_[np.nan, np.diff(c)]
            up, dn = roll(np.where(d > 0, d, 0.0), int(nums[0]), np.sum), roll(np.where(d < 0, -d, 0.0), int(nums[0]), np.sum)
            return 100 * (up - dn) / safe(up + dn)
        if kind == "trix":
            e = _ema(_ema(_ema(c, nums[0]), nums[0]), nums[0])
            return 100 * (e - shift(e, 1)) / safe(shift(e, 1))
        if kind == "tsi":
            d = np.r_[np.nan, np.diff(c)]
            return 100 * _ema(_ema(d, nums[0]), nums[1]) / safe(_ema(_ema(np.abs(d), nums[0]), nums[1]))
        if kind == "uo":
            pc = shift(c, 1)
            bp, tr = c - np.fmin(l, pc), np.fmax(h, pc) - np.fmin(l, pc)
            a, b, d = (roll(bp, int(n), np.sum) / safe(roll(tr, int(n), np.sum)) for n in nums)
            return 100 * (4 * a + 2 * b + d) / 7
        if kind == "ao":
            m = (h + l) / 2
            return _sma(m, 5) - _sma(m, 34)
    raise ChartinkError(f"'{kind}' is not an indicator")


# ------------------------------------------------------------------------------------------------ working it out
BACK = 260          # candles a function of a calculation looks back over, beyond its own length


class Calc:
    def __init__(self, frames):
        self.frames, self.tables, self.series, self.memo = frames, {}, {}, {}

    def table(self, tf):
        t = self.tables.get(tf)
        if t is None:
            f = self.frames.get(_base(tf))
            if f is None or not len(f):
                return None
            if tf.startswith("x:"):
                from lab import charttf as TF
                rule = {"x:q": "3mo", "x:y": "12mo"}.get(tf) or tf[2:]
                t = TF.resample(f[["open", "high", "low", "close", "volume"]], rule)
                t["vwap"] = (t["high"] + t["low"] + t["close"]) / 3
            else:
                t = f
            self.tables[tf] = t
        return t

    def column(self, tf, kind, nums):
        key = (tf, kind, tuple(nums))
        s = self.series.get(key)
        if s is None:
            f = self.table(tf)
            s = self.series[key] = None if f is None else indicator(kind, nums, f)
        return s

    def value(self, n, back=0):
        """The calculation `back` candles ago (each term counted on its own timeframe); None when it is not known."""
        key = (id(n), back)
        if key in self.memo:
            return self.memo[key]
        v = self.memo[key] = self._value(n, back)
        return v

    def _value(self, n, back):
        k = n[0]
        if k == "num":
            return n[1]
        if k == "neg":
            v = self.value(n[1], back)
            return None if v is None else -v
        if k == "ago":
            return self.value(n[2], back + n[1])
        if k in ("+", "-", "*", "/"):
            a, b = self.value(n[1], back), self.value(n[2], back)
            if a is None or b is None or k == "/" and b == 0:
                return None
            return a + b if k == "+" else a - b if k == "-" else a * b if k == "*" else a / b
        _, tf, ago, kind, nums, source = n
        at = back + ago
        if kind.startswith("f_"):                       # company figures: a quarter or a year back, not a candle
            from . import fundamentals as FU
            sym = next((t.attrs["sym"] for t in self.frames.values() if getattr(t, "attrs", {}).get("sym")), None)
            if sym is None or tf in ("w", "mo") or (tf not in ("x:q", "x:y") and at):
                return None                              # no history of market cap or PE is kept, and "weekly" or "hourly" sales mean nothing
            close = None
            for t in (self.table("d"), *self.frames.values()):       # the newest close there is, to move market cap and PE with the price
                if t is not None and len(t):
                    close = float(t["close"].iloc[-1])
                    break
            return FU.value(sym, kind, "q" if tf == "x:q" else "y", at if tf in ("x:q", "x:y") else 0, close)
        if kind.startswith("math_") or kind in ("greatest", "least"):
            got = [self.value(a, at) for a in nums]
            if any(g is None for g in got):
                return None
            if kind in ("greatest", "least"):
                return (max if kind == "greatest" else min)(got)
            f = kind[5:]
            try:
                return {"abs": abs, "sqrt": math.sqrt, "round": lambda x: math.floor(x + 0.5), "ceil": math.ceil, "floor": math.floor, "log": math.log}[f](got[0])
            except ValueError:
                return None
        if kind in ("count", "countstreak"):
            size = self.value(nums[0], at)
            if size is None or not 1 <= size <= 1000:
                return None
            got = [self.truth(source, at + i) for i in range(int(size))]
            if all(g is None for g in got):
                return None
            if kind == "count":
                return float(sum(g is True for g in got))
            streak = 0
            for g in got:
                if g is not True:
                    break
                streak += 1
            return float(streak)
        if kind == "change":
            now, was = self.column(tf, "close", []), None
            if now is None or len(now) - 1 - at < 1:
                return None
            was = now[len(now) - 2 - at]
            return None if not was else (now[len(now) - 1 - at] / was - 1) * 100
        if source is not None and not (source[0] == "term" and source[1] == tf and source[2] == 0 and source[3] == "close" and kind not in ("max", "min", "sum")):
            return self.over(n, at)
        col = self.column(tf, kind, nums) if source is None else self.column_of(tf, kind, nums)
        if col is None:
            return None
        i = len(col) - 1 - at
        if i < 0:
            return None
        v = float(col[i])
        return v if math.isfinite(v) else None

    def column_of(self, tf, kind, nums):
        """A function of the close of its own timeframe: worked out on the whole column."""
        key = (tf, "of", kind, tuple(nums))
        s = self.series.get(key)
        if s is None:
            f = self.table(tf)
            s = self.series[key] = None if f is None else _series_fn(kind, _arr(f, "close"), nums, f)
        return s

    def over(self, n, at):
        """A function of any series: the series is worked out candle by candle first."""
        _, tf, _, kind, nums, source = n
        key = ("over", id(n))
        got = self.series.get(key)
        if got is None:
            f = self.table(tf)
            if f is None:
                return None
            if source[0] == "term" and source[5] is None and source[2] == 0 and source[1] == tf and not source[3].startswith(("math_", "count")) and source[3] not in ("greatest", "least", "change"):
                x = self.column(tf, source[3], source[4])                # a plain column: no need to go candle by candle
                vals = _series_fn(kind, x, nums, f)
            else:
                size = min(len(f), BACK + 3 * int(max(nums)))
                x = np.array([np.nan if (v := self.value(source, i)) is None else v for i in range(size - 1, -1, -1)], dtype=float)
                tail = f.iloc[-size:]
                vals = np.r_[np.full(len(f) - size, np.nan), _series_fn(kind, x, nums, tail)]
            got = self.series[key] = vals
        i = len(got) - 1 - at
        if i < 0:
            return None
        v = float(got[i])
        return v if math.isfinite(v) else None

    def truth(self, n, back=0):
        """True, False, or None when a value is not known."""
        k = n[0]
        if k == "not":
            v = self.truth(n[1], back)
            return None if v is None else not v
        if k in ("and", "or"):
            got = [self.truth(x, back) for x in n[1:]]
            if k == "and":
                return False if False in got else None if None in got else True
            return True if True in got else None if None in got else False
        _, op, a, b = n
        x, y = self.value(a, back), self.value(b, back)
        if x is None or y is None:
            return None
        if op in E.CROSS:
            x0, y0 = self.value(a, back + 1), self.value(b, back + 1)
            if x0 is None or y0 is None:
                return None
            return (x > y and x0 <= y0) if op == "crosses_above" else (x < y and x0 >= y0)
        if op == "!=":
            return not E.OPS["=="](x, y)
        return bool(E.OPS[op](x, y))


def _show(v):
    """A number as shown: two decimals, more when it is small so that it does not read as 0.0."""
    return E._num(v) if abs(v) >= 0.01 or v == 0 else float(f"{v:.4g}")


def check(frames, text):
    """One condition as ps/engine.py reports it: {"ok", "text", "values"}."""
    tree = compiled(text)
    c = Calc(frames)
    ok = c.truth(tree)
    values = {}
    if tree[0] == "cmp":
        x, y = c.value(tree[2]), c.value(tree[3])
        values = {k: _show(v) for k, v in (("lhs", x), ("rhs", y)) if v is not None}
    if ok is None:
        return {"ok": None, "text": f"not enough data for {text}", "values": {}}
    seen = f" ({values['lhs']} vs {values['rhs']})" if len(values) == 2 else ""
    return {"ok": bool(ok), "text": f"{text}{seen}", "values": values}
