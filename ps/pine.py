"""A Pine Script (versions 5 and 6) interpreter for your own chart indicators.

Version 6 (TradingView's default since late 2024) reads the same way for everything below; the differences that
matter here are handled: dividing two whole numbers gives a fraction, `and` / `or` stop as soon as the answer is
known, a bool is never na (an na condition is false), and the removed `transp` argument is ignored. The script's
`//@version=` line is read: 5 and 6 run, older versions get a message to convert them first.

TradingView's Pine Script is the language most traders already write indicators in. This module reads a
practical part of it and runs it on the chart's candles, bar by bar, the way Pine does: every line runs once per
candle, from the oldest to the newest, and `x[1]` is the value `x` had one candle earlier.

What it understands
    indicator() / study(), input.int/float/bool/string/source/color and input()
    var / varip, typed declarations (float x = ...), :=, +=, -=, *=, /=, tuples ([a, b] = f())
    if / else if / else, for i = a to b [by s], while, break, continue, ternary ?:, and / or / not
    your own functions, one line (f(x) => x * 2) or a block
    the price series open, high, low, close, volume, hl2, hlc3, ohlc4, hlcc4, time, bar_index, and history [n]
    ta.: sma ema rma wma vwma hma rsi atr tr stdev highest lowest change mom roc crossover crossunder cross
         rising falling barssince valuewhen cum macd bb stoch cci mfi vwap supertrend dmi pivothigh pivotlow
         linreg correlation
    nifty.: close change sma ema roc;  daily.: open high low close sma ema narrowest  (this app's own: ps/pinedata.py)
    math.: abs max min round sqrt pow log log10 exp sign floor ceil avg sum pi e;  nz, na, fixnan
    color.new, color.rgb and the named colors;  str.tostring
    plot, plotshape, plotchar, hline, bgcolor, barcolor  (fill, alert and the like are skipped)
    alertcondition: nothing is drawn; STOCKS IN RADAR reads it (ps/radar.py)

strategy() scripts run too, as your own trade setups (ps/pinestrat.py).
What it does not: request.security (other symbols or timeframes), drawings (line.new, label.new,
box.new, table.*), arrays, matrices, maps, methods, types and imports. A script that uses one gets a plain
message naming the line, never a silent wrong answer.

The interpreter never hands your code to Python: it reads it into a tree and walks the tree, with a cap on the
work one run may do, so a runaway loop stops with a message instead of freezing the app."""
import calendar
import math
import re
import time as _time

from . import pinedata as PD
from . import pinestrat as PS

MAX_BARS = 5000
MAX_STEPS = 4_000_000          # expression evaluations per run
MAX_SECONDS = 20.0            # of its own work. A laptop on battery needs four times as long as plugged in; the app waits 30 for an answer
MAX_LOOP = 10_000              # iterations of one loop on one bar
MAX_SOURCE = 40_000            # characters
MAX_TEXT = 4096                # characters in one text value, as in Pine


class PineError(Exception):
    def __init__(self, msg, line=None):
        super().__init__(msg)
        self.msg, self.line = msg, line

    def text(self):
        return f"line {self.line}: {self.msg}" if self.line else self.msg


# ---------------------------------------------------------------------------------------------------- lexer
TOKEN = re.compile(r"""
    (?P<ws>[ \t]+)
  | (?P<num>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?)
  | (?P<str>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')
  | (?P<color>\#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?\b)
  | (?P<id>[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)*)
  | (?P<op>:=|=>|==|!=|<=|>=|\+=|-=|\*=|/=|%=|[-+*/%<>=?:,()\[\]])
""", re.X)
KEYWORDS = {"if", "else", "for", "to", "by", "while", "var", "varip", "and", "or", "not", "true", "false", "break", "continue",
            "import", "export", "method", "type", "switch"}
TYPES = {"int", "float", "bool", "string", "color", "series", "simple", "const", "line", "label", "box", "table"}


class Tok:
    __slots__ = ("kind", "val", "line")

    def __init__(self, kind, val, line):
        self.kind, self.val, self.line = kind, val, line

    def __repr__(self):
        return f"{self.kind}:{self.val}"


def _strip_comment(s):
    out, q = [], None
    i = 0
    while i < len(s):
        c = s[i]
        if q:
            out.append(c)
            if c == "\\" and i + 1 < len(s):
                out.append(s[i + 1])
                i += 1
            elif c == q:
                q = None
        elif c in "\"'":
            q = c
            out.append(c)
        elif s.startswith("//", i):
            break
        else:
            out.append(c)
        i += 1
    return "".join(out).rstrip()


def _tokens(text, line):
    toks, i = [], 0
    while i < len(text):
        m = TOKEN.match(text, i)
        if not m:
            raise PineError(f"unexpected character {text[i]!r}", line)
        i = m.end()
        k = m.lastgroup
        if k == "ws":
            continue
        v = m.group(k)
        if k == "id" and v in KEYWORDS:
            k = "kw"
        toks.append(Tok(k, v, line))
    return toks


def _indent(raw):
    n = 0
    for c in raw:
        if c == " ":
            n += 1
        elif c == "\t":
            n += 4
        else:
            break
    return n


def logical_lines(src):
    """[(indent spaces, [tokens], first line number)], with continuation lines joined."""
    if len(src) > MAX_SOURCE:
        raise PineError(f"the script is longer than {MAX_SOURCE} characters")
    raw = src.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out, cur = [], None
    for no, line in enumerate(raw, 1):
        body = _strip_comment(line)
        if not body.strip():
            continue
        ind = _indent(body)
        toks = _tokens(body.strip(), no)
        if cur is not None:
            depth = sum(1 for t in cur[1] if t.val in "([") - sum(1 for t in cur[1] if t.val in ")]") if cur[1] else 0
            last = cur[1][-1]
            cont_op = last.kind == "op" and last.val in {"+", "-", "*", "/", "%", ",", "?", ":", "==", "!=", "<", ">", "<=", ">=", "=", ":=", "("} \
                or (last.kind == "kw" and last.val in ("and", "or", "not"))
            if depth > 0 or cont_op or (ind > cur[0] and ind % 4 != 0):
                cur[1].extend(toks)
                continue
            out.append(cur)
        cur = [ind, toks, no]
    if cur is not None:
        out.append(cur)
    return out


# ---------------------------------------------------------------------------------------------------- parser
class N:
    """A node of the script's tree: kind, fields and the line it came from."""
    __slots__ = ("k", "a", "line", "id")
    _next = [0]

    def __init__(self, k, line, **a):
        self.k, self.a, self.line = k, a, line
        N._next[0] += 1
        self.id = N._next[0]

    def __getattr__(self, name):
        try:
            return self.a[name]
        except KeyError:
            raise AttributeError(name)


class Parser:
    def __init__(self, toks, line):
        self.t, self.i, self.line = toks, 0, line

    def peek(self, o=0):
        j = self.i + o
        return self.t[j] if j < len(self.t) else None

    def eat(self, val=None, kind=None):
        t = self.peek()
        if t is None or (val is not None and t.val != val) or (kind is not None and t.kind != kind):
            want = val or kind or "more"
            got = t.val if t else "the end of the line"
            raise PineError(f"expected {want!r} but found {got!r}", self.line)
        self.i += 1
        return t

    def at(self, val):
        t = self.peek()
        return t is not None and t.val == val and t.kind in ("op", "kw")

    def done(self):
        return self.i >= len(self.t)

    # expressions, lowest precedence first
    def expr(self):
        c = self.or_()
        if self.at("?"):
            self.eat("?")
            a = self.expr()
            self.eat(":")
            b = self.expr()
            return N("tern", self.line, c=c, yes=a, no=b)
        return c

    def or_(self):
        x = self.and_()
        while self.at("or"):
            self.eat()
            x = N("bool", self.line, op="or", l=x, r=self.and_())
        return x

    def and_(self):
        x = self.not_()
        while self.at("and"):
            self.eat()
            x = N("bool", self.line, op="and", l=x, r=self.not_())
        return x

    def not_(self):
        if self.at("not"):
            self.eat()
            return N("not", self.line, x=self.not_())
        return self.cmp()

    def cmp(self):
        x = self.add()
        while self.peek() and self.peek().kind == "op" and self.peek().val in ("==", "!=", "<", ">", "<=", ">="):
            op = self.eat().val
            x = N("bin", self.line, op=op, l=x, r=self.add())
        return x

    def add(self):
        x = self.mul()
        while self.peek() and self.peek().kind == "op" and self.peek().val in ("+", "-"):
            op = self.eat().val
            x = N("bin", self.line, op=op, l=x, r=self.mul())
        return x

    def mul(self):
        x = self.unary()
        while self.peek() and self.peek().kind == "op" and self.peek().val in ("*", "/", "%"):
            op = self.eat().val
            x = N("bin", self.line, op=op, l=x, r=self.unary())
        return x

    def unary(self):
        if self.peek() and self.peek().kind == "op" and self.peek().val in ("-", "+"):
            op = self.eat().val
            x = self.unary()
            return x if op == "+" else N("neg", self.line, x=x)
        return self.postfix()

    def postfix(self):
        x = self.primary()
        while True:
            if self.at("("):
                if x.k != "name":
                    raise PineError("only a named function can be called", self.line)
                x = N("call", self.line, fn=x.name, args=self.args())
            elif self.at("["):
                self.eat("[")
                off = self.expr()
                self.eat("]")
                x = N("hist", self.line, x=x, off=off)
            else:
                return x

    def args(self):
        self.eat("(")
        pos, kw = [], {}
        while not self.at(")"):
            t, t2 = self.peek(), self.peek(1)
            if t is not None and t.kind == "id" and t2 is not None and t2.val == "=" and t2.kind == "op":
                self.eat()
                self.eat("=")
                kw[t.val] = self.expr()
            else:
                if kw:
                    raise PineError("a positional argument cannot follow a named one", self.line)
                pos.append(self.expr())
            if not self.at(")"):
                self.eat(",")
        self.eat(")")
        return (pos, kw)

    def primary(self):
        t = self.peek()
        if t is None:
            raise PineError("the line ends too early", self.line)
        if t.kind == "num":
            self.eat()
            v = float(t.val)
            return N("lit", self.line, v=int(v) if re.fullmatch(r"\d+", t.val) else v)
        if t.kind == "str":
            self.eat()
            s = t.val[1:-1]
            s = re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s)
            return N("lit", self.line, v=s)
        if t.kind == "color":
            self.eat()
            return N("lit", self.line, v=Color.parse(t.val))
        if t.kind == "kw" and t.val in ("true", "false"):
            self.eat()
            return N("lit", self.line, v=t.val == "true")
        if t.kind == "kw" and t.val in ("switch", "import", "method", "type", "export"):
            raise PineError(f"'{t.val}' is not supported here", self.line)
        if t.kind == "id":
            self.eat()
            return N("name", self.line, name=t.val)
        if t.val == "(":
            self.eat("(")
            x = self.expr()
            self.eat(")")
            return x
        if t.val == "[":
            self.eat("[")
            items = []
            while not self.at("]"):
                items.append(self.expr())
                if not self.at("]"):
                    self.eat(",")
            self.eat("]")
            return N("tuple", self.line, items=items)
        raise PineError(f"unexpected {t.val!r}", self.line)


def parse(src):
    """The script's statements as a tree. Raises PineError naming the line on a mistake."""
    lines = logical_lines(src)
    pos = [0]

    def block(indent):
        out = []
        while pos[0] < len(lines):
            ind, toks, no = lines[pos[0]]
            if ind < indent:
                break
            if ind > indent:
                raise PineError("this line is indented more than the line before it", no)
            pos[0] += 1
            out.append(statement(toks, no, indent))
        return out

    def child_block(indent, no):
        if pos[0] >= len(lines) or lines[pos[0]][0] <= indent:
            raise PineError("this needs an indented block under it", no)
        return block(lines[pos[0]][0])

    def statement(toks, no, indent):
        p = Parser(toks, no)
        t = toks[0]
        if t.kind == "kw" and t.val == "if":
            return if_stmt(p, no, indent)
        if t.kind == "kw" and t.val == "for":
            p.eat("for")
            var = p.eat(kind="id").val
            p.eat("=")
            a = p.expr()
            p.eat("to")
            b = p.expr()
            step = None
            if p.at("by"):
                p.eat("by")
                step = p.expr()
            if not p.done():
                raise PineError("'for ... in' loops are not supported; use 'for i = a to b'", no)
            return N("for", no, var=var, lo=a, hi=b, step=step, body=child_block(indent, no))
        if t.kind == "kw" and t.val == "while":
            p.eat("while")
            c = p.expr()
            return N("while", no, c=c, body=child_block(indent, no))
        if t.kind == "kw" and t.val in ("break", "continue"):
            return N(t.val, no)
        if t.kind == "kw" and t.val in ("import", "export", "method", "type"):
            raise PineError(f"'{t.val}' is not supported", no)
        # function definition: name(params) => ...
        if t.kind == "id" and len(toks) > 2 and toks[1].val == "(":
            depth, j = 0, 1
            while j < len(toks):
                if toks[j].val == "(":
                    depth += 1
                elif toks[j].val == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j + 1 < len(toks) and toks[j + 1].val == "=>":
                params = []
                for k in range(2, j):
                    tk = toks[k]
                    if tk.kind == "id" and tk.val not in TYPES:
                        if k + 1 < j and toks[k + 1].val == "=":
                            raise PineError("default values for function parameters are not supported", no)
                        if not (k + 1 < j and toks[k + 1].kind == "id"):
                            params.append(tk.val)
                    elif tk.val not in (",",) and tk.val not in TYPES:
                        raise PineError("a function's parameters must be plain names", no)
                p.i = j + 2
                if p.done():
                    body = child_block(indent, no)
                else:
                    body = [N("expr", no, x=p.expr())]
                    if not p.done():
                        raise PineError(f"unexpected {p.peek().val!r}", no)
                return N("def", no, name=t.val, params=params, body=body)
        # tuple: [a, b] = expr
        if t.val == "[" and any(x.val == "=" for x in toks):
            p.eat("[")
            names = []
            while not p.at("]"):
                names.append(p.eat(kind="id").val)
                if not p.at("]"):
                    p.eat(",")
            p.eat("]")
            op = p.eat().val
            if op not in ("=", ":="):
                raise PineError("expected '=' after the names", no)
            x = rhs(p, no, indent)
            return N("tassign", no, names=names, x=x)
        # declarations and assignments
        mode = None
        if t.kind == "kw" and t.val in ("var", "varip"):
            mode = "var"
            p.eat()
        while p.peek() and p.peek().kind == "id" and p.peek().val in TYPES and p.peek(1) is not None and p.peek(1).kind == "id":
            p.eat()
        t0, t1 = p.peek(), p.peek(1)
        if t0 is not None and t0.kind == "id" and t1 is not None and t1.kind == "op" and t1.val in ("=", ":=", "+=", "-=", "*=", "/=", "%="):
            p.eat()
            op = p.eat().val
            x = rhs(p, no, indent)
            if op == "=":
                return N("decl", no, name=t0.val, x=x, var=mode == "var")
            return N("assign", no, name=t0.val, op=op, x=x)
        if mode:
            raise PineError("expected a name after 'var'", no)
        x = p.expr()
        if not p.done():
            raise PineError(f"unexpected {p.peek().val!r}", no)
        return N("expr", no, x=x)

    def rhs(p, no, indent):
        if p.at("if"):
            return if_stmt(p, no, indent, as_value=True)
        x = p.expr()
        if not p.done():
            raise PineError(f"unexpected {p.peek().val!r}", no)
        return x

    def if_stmt(p, no, indent, as_value=False):
        p.eat("if")
        c = p.expr()
        if not p.done():
            raise PineError(f"unexpected {p.peek().val!r} after the condition", no)
        branches = [(c, child_block(indent, no))]
        other = None
        while pos[0] < len(lines) and lines[pos[0]][0] == indent and lines[pos[0]][1][0].val == "else":
            ind, toks, no2 = lines[pos[0]]
            pos[0] += 1
            q = Parser(toks, no2)
            q.eat("else")
            if q.at("if"):
                q.eat("if")
                c2 = q.expr()
                branches.append((c2, child_block(indent, no2)))
            else:
                other = child_block(indent, no2)
                break
        return N("if", no, branches=branches, other=other, value=as_value)

    return block(0)


# ---------------------------------------------------------------------------------------------------- values
class Color:
    __slots__ = ("r", "g", "b", "a")

    def __init__(self, r, g, b, a=1.0):
        self.r, self.g, self.b, self.a = int(r), int(g), int(b), float(a)

    @staticmethod
    def parse(s):
        s = s.lstrip("#")
        a = int(s[6:8], 16) / 255 if len(s) == 8 else 1.0
        return Color(int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), a)

    def css(self):
        return f"rgba({self.r},{self.g},{self.b},{round(self.a, 3)})"

    def __eq__(self, o):
        return isinstance(o, Color) and (self.r, self.g, self.b, self.a) == (o.r, o.g, o.b, o.a)

    def __hash__(self):
        return hash((self.r, self.g, self.b, self.a))


NAMED = {"red": "#F23645", "green": "#089981", "blue": "#2962FF", "orange": "#FF9800", "yellow": "#FFEB3B", "purple": "#9C27B0",
         "aqua": "#00BCD4", "teal": "#089981", "white": "#FFFFFF", "black": "#363A45", "gray": "#787B86", "silver": "#B2B5BE",
         "lime": "#00E676", "maroon": "#880E4F", "navy": "#311B92", "olive": "#808000", "fuchsia": "#E040FB"}
CONST = {f"color.{k}": Color.parse(v) for k, v in NAMED.items()}
CONST.update(PS.CONST)
CONST.update({"plot.style_line": "line", "plot.style_linebr": "line", "plot.style_stepline": "stepline", "plot.style_histogram": "histogram",
              "plot.style_columns": "histogram", "plot.style_area": "area", "plot.style_areabr": "area", "plot.style_circles": "circles",
              "plot.style_cross": "circles",
              "shape.triangleup": "arrowUp", "shape.arrowup": "arrowUp", "shape.labelup": "arrowUp", "shape.triangledown": "arrowDown",
              "shape.arrowdown": "arrowDown", "shape.labeldown": "arrowDown", "shape.circle": "circle", "shape.cross": "circle",
              "shape.xcross": "circle", "shape.square": "square", "shape.diamond": "square", "shape.flag": "square",
              "location.abovebar": "aboveBar", "location.belowbar": "belowBar", "location.absolute": "inBar", "location.top": "aboveBar",
              "location.bottom": "belowBar", "size.auto": "small", "size.tiny": "tiny", "size.small": "small", "size.normal": "normal",
              "size.large": "large", "size.huge": "huge", "hline.style_solid": "solid", "hline.style_dashed": "dashed",
              "hline.style_dotted": "dotted", "display.all": "all", "display.none": "none", "math.pi": math.pi, "math.e": math.e,
              "na": None, "barstate.isconfirmed": True, "format.price": "price", "format.volume": "volume", "format.percent": "percent",
              "position.top_right": "top_right", "extend.none": "none", "xloc.bar_index": "bar_index", "yloc.price": "price"})
UNSUPPORTED = ("request.", "strategy.", "line.", "label.", "box.", "table.", "array.", "matrix.", "map.", "polyline.", "chart.point", "ticker.",
               "runtime.", "log.", "timeframe.change", "linefill.")


BIG = 1 << 62                  # past this a whole number is kept as a fraction, as Pine's 64-bit numbers cannot hold it


def isna(v):
    return v is None or (isinstance(v, float) and math.isnan(v))


def num(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return None if isinstance(v, float) and math.isnan(v) else v
    return None


def truthy(v):
    if v is None:
        return False
    if isinstance(v, float) and math.isnan(v):
        return False
    return bool(v)


class Stop(Exception):
    pass


class Break(Exception):
    pass


class Continue(Exception):
    pass


# ---------------------------------------------------------------------------------------------------- ta state
class Series:
    """The values one call site has seen, oldest first (Pine's 'series' for that call)."""
    __slots__ = ("v", "gap")

    def __init__(self):
        self.v = []
        self.gap = -1             # where the latest empty value is, so a window need not be searched for one

    def push(self, x):
        if x is None or x != x:
            self.gap = len(self.v)
        self.v.append(x)

    def back(self, k):
        return self.v[-1 - k] if len(self.v) > k else None

    def window(self, n):
        if len(self.v) < n:
            return None
        return None if self.gap >= len(self.v) - n else self.v[-n:]


def _sma(buf, n):
    w = buf.window(n)
    return sum(w) / n if w else None


class Avg:
    """Pine's running averages. rma (Wilder) starts from the simple average of the first `n` values; ema starts
    from the first value and is shown once `n` values are in (as pine_ema in Pine's manual, and as the scans'
    own EMA)."""
    __slots__ = ("alpha", "n", "seed", "val", "count", "ema")

    def __init__(self, n, alpha, ema=False):
        self.n, self.alpha, self.seed, self.val, self.count, self.ema = n, alpha, [], None, 0, ema

    def push(self, x):
        if isna(x):
            return self.val if (not self.ema or self.count >= self.n) else None
        if self.ema:
            self.count += 1
            self.val = x if self.val is None else self.alpha * x + (1 - self.alpha) * self.val
            return self.val if self.count >= self.n else None
        if self.val is None:
            self.seed.append(x)
            if len(self.seed) >= self.n:
                self.val = sum(self.seed[-self.n:]) / self.n
            return self.val
        self.val = self.alpha * x + (1 - self.alpha) * self.val
        return self.val


def _len(v, name="length"):
    v = num(v)
    if v is None or v < 1 or v == math.inf:
        raise PineError(f"{name} must be a number of at least 1")
    return int(v)


# ---------------------------------------------------------------------------------------------------- the run
class Run:
    def __init__(self, tree, bars, tf=""):
        self.tree = tree
        self.n = len(bars["close"])
        self.b = bars
        self.tf = tf
        self.i = 0
        self.vars = {}            # name -> current value
        self.hist = {}            # name -> list over bars
        self.varinit = set()
        self.kept = {}            # (function call context, name) -> the value of a `var` declared inside a function
        self.funcs = {}
        self.state = {}           # (context, node id) -> state
        self.ctx = ()
        self.steps = 0
        self.t0 = _time.thread_time()
        self.meta = {"title": "My indicator", "overlay": False}
        self.inputs = {}
        self.over = {}            # inputs you changed in the settings box: title -> value
        self.plots = {}
        self.order = []
        self.shapes = []
        self.hlines = {}
        self.bg = {}              # each bgcolor() of the script -> [its colour on every candle, its offset]
        self.barc = {}            # each barcolor(), likewise
        self.warnings = []
        self.local = None         # function scope: dict of names
        self.lhist = {}           # (function call context, name) -> list over bars
        self.hist_needed = set()
        self._pre = {}            # precomputed series (OBV, session VWAP)
        self.lazy = False         # version 6 skips the right side of and / or when the left side decides
        self.book = None          # the simulated position of a strategy() script (ps/pinestrat.py)
        self.data = None          # Nifty's and the daily prices (ps/pinedata.py)
        self.signals = {}         # each alertcondition() and plotshape() of the script -> its title and where it was true

    # -- helpers
    def warn(self, msg):
        if msg not in self.warnings and len(self.warnings) < 20:
            self.warnings.append(msg)

    def st(self, node, make):
        key = (self.ctx, node.id)
        s = self.state.get(key)
        if s is None:
            s = self.state[key] = make()
        return s

    def signal(self, node, kind, title, on, part=""):
        """An alert or a marker of the script, true or not on this candle. Kept apart from `shapes`, which stops at 5000
        (oldest first) and holds where a marker is drawn, not the candle its condition was true on."""
        s = self.signals.get((self.ctx, node.id, part))
        if s is None:
            s = self.signals[(self.ctx, node.id, part)] = {"kind": kind, "title": title, "line": node.line, "on": bytearray(self.n)}
        s["title"] = title or s["title"]
        if on:
            s["on"][self.i] = 1

    def series(self, node, slot=0):
        return self.st(node, lambda: {}).setdefault(slot, Series())

    # -- bar loop
    def execute(self):
        for node in self.tree:
            if node.k == "def":
                self.funcs[node.name] = node
        body = [x for x in self.tree if x.k != "def"]
        for i in range(self.n):
            self.i = i
            if self.book is not None:
                self.book.bar(i)
            self.block(body)
            if self.book is not None:
                self.book.end_bar(i)
            for name, v in self.vars.items():
                h = self.hist.get(name)
                if h is None:
                    h = self.hist[name] = [None] * self.n
                h[i] = v

    def block(self, stmts):
        last = None
        for s in stmts:
            last = self.stmt(s)
        return last

    def stmt(self, s):
        k = s.k
        if k == "expr":
            return self.ev(s.x)
        if k == "decl":
            scope = self.local if self.local is not None else self.vars
            if s.var:
                key = (self.ctx, s.id)
                if key in self.varinit:
                    if self.local is not None:
                        scope[s.name] = self.kept.get((self.ctx, s.name))
                    return scope.get(s.name)
                self.varinit.add(key)
            v = self.value_of(s.x)
            scope[s.name] = v
            if s.var and self.local is not None:
                self.kept[(self.ctx, s.name)] = v
            return v
        if k == "assign":
            scope = self.local if (self.local is not None and s.name in self.local) else self.vars
            if s.name not in scope:
                raise PineError(f"'{s.name}' has not been declared yet (use = the first time)", s.line)
            v = self.value_of(s.x)
            if s.op != ":=":
                v = self.arith(s.op[0], scope[s.name], v, s.line)
            scope[s.name] = v
            return v
        if k == "tassign":
            v = self.value_of(s.x)
            if not isinstance(v, list):
                raise PineError("the right side does not give several values", s.line)
            if len(v) < len(s.names):
                raise PineError(f"the right side gives {len(v)} values, not {len(s.names)}", s.line)
            scope = self.local if self.local is not None else self.vars
            for name, x in zip(s.names, v):
                scope[name] = x
            return v
        if k == "if":
            return self.if_(s)
        if k == "for":
            a, b = num(self.ev(s.lo)), num(self.ev(s.hi))
            step = num(self.ev(s.step)) if s.step is not None else 1
            if a is None or b is None or not step:
                return None
            step = abs(step) if b >= a else -abs(step)          # Pine counts down by itself when `to` is below `from`
            scope = self.local if self.local is not None else self.vars
            x, count, last = a, 0, None
            while (x <= b) if step > 0 else (x >= b):
                scope[s.var] = x
                count += 1
                if count > MAX_LOOP:
                    raise PineError(f"a loop ran more than {MAX_LOOP} times on one candle", s.line)
                try:
                    last = self.block(s.body)
                except Break:
                    break
                except Continue:
                    pass
                x += step
            return last
        if k == "while":
            count, last = 0, None
            while truthy(self.ev(s.c)):
                count += 1
                if count > MAX_LOOP:
                    raise PineError(f"a loop ran more than {MAX_LOOP} times on one candle", s.line)
                try:
                    last = self.block(s.body)
                except Break:
                    break
                except Continue:
                    pass
            return last
        if k == "break":
            raise Break()
        if k == "continue":
            raise Continue()
        if k == "def":
            raise PineError("define functions at the top level of the script", s.line)
        raise PineError(f"cannot run this line ({k})", s.line)

    def value_of(self, x):
        return self.if_(x) if x.k == "if" else self.ev(x)

    def if_(self, s):
        for c, body in s.branches:
            if truthy(self.ev(c)):
                return self.block(body)
        if s.other is not None:
            return self.block(s.other)
        return None

    # -- expressions
    def ev(self, x):
        self.steps += 1
        if self.steps % 20000 == 0:
            if self.steps > MAX_STEPS:
                raise PineError("the script needs too much work for this many candles (more than 4 million steps)", x.line)
            if _time.thread_time() - self.t0 > MAX_SECONDS:       # its own work, not the time a busy computer, a scan or a clock change took
                raise PineError(f"the script took longer than {MAX_SECONDS:g} seconds", x.line)
        k = x.k
        if k == "lit":
            return x.v
        if k == "name":
            return self.name(x.name, x.line)
        if k == "bin":
            a, b = self.ev(x.l), self.ev(x.r)
            return self.arith(x.op, a, b, x.line)
        if k == "bool":
            a = truthy(self.ev(x.l))
            if not self.lazy:              # version 5 works out both sides, so an average inside a condition sees every candle
                b = truthy(self.ev(x.r))
                return (a and b) if x.op == "and" else (a or b)
            if x.op == "and":
                return a and truthy(self.ev(x.r))
            return a or truthy(self.ev(x.r))
        if k == "not":
            return not truthy(self.ev(x.x))
        if k == "neg":
            v = num(self.ev(x.x))
            return None if v is None else -v
        if k == "tern":
            return self.ev(x.yes) if truthy(self.ev(x.c)) else self.ev(x.no)
        if k == "hist":
            return self.history(x)
        if k == "call":
            v = self.call(x)
            if x.id in self.hist_needed:
                rec = self.st(x, lambda: {}).setdefault("_hist", {})
                rec[self.i] = v
            return v
        if k == "tuple":
            return [self.ev(y) for y in x.items]
        raise PineError(f"cannot work out this expression ({k})", x.line)

    def arith(self, op, a, b, line):
        if op in ("==", "!="):
            if isna(a) or isna(b):
                return False if op == "==" else (not (isna(a) and isna(b)))
            eq = a == b
            return eq if op == "==" else not eq
        if op == "+" and (isinstance(a, str) or isinstance(b, str)):
            if a is None or b is None:
                return None
            v = f"{_fmt(a)}{_fmt(b)}"
            if len(v) > MAX_TEXT:
                raise PineError(f"a text is longer than {MAX_TEXT} characters", line)
            return v
        a, b = num(a), num(b)
        if a is None or b is None:
            return False if op in ("<", ">", "<=", ">=") else None
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            v = a * b
            return v if isinstance(v, float) or abs(v) < BIG else float(v)      # whole numbers must not grow without end
        if op == "/":
            if b == 0:
                return None
            r = a / b
            return r
        if op == "%":
            return None if b == 0 else math.fmod(a, b)
        if op == "<":
            return a < b
        if op == ">":
            return a > b
        if op == "<=":
            return a <= b
        if op == ">=":
            return a >= b
        raise PineError(f"unknown operator {op}", line)

    def close_time(self, i):
        """When candle i ends (seconds): the market's close at the latest. A week and a month end at the close of their last weekday."""
        t = self.b["time"][i]
        day = (t + 19800) // 86400                              # India's date, in days
        shut = lambda d: d * 86400 - 19800 + (15 * 60 + 30) * 60
        mins = PS.TF_MINUTES.get(self.tf)
        if mins:
            return min(t + mins * 60, shut(day)) if t < shut(day) else t + mins * 60
        if self.tf in ("1wk", "1mo"):
            if self.tf == "1mo":
                d = _time.gmtime(day * 86400)
                day = calendar.timegm((d.tm_year + d.tm_mon // 12, d.tm_mon % 12 + 1, 1, 0, 0, 0)) // 86400 - 1
                return shut(day - max(0, _time.gmtime(day * 86400).tm_wday - 4))
            return shut(day + max(0, 4 - _time.gmtime(day * 86400).tm_wday))
        if self.tf == "1d":
            return shut(day)
        return self.b["time"][i + 1] if i + 1 < self.n else None

    def builtin_series(self, name, i):
        b = self.b
        if i < 0:
            return None
        if name in ("open", "high", "low", "close", "volume"):
            return b[name][i]
        if name == "hl2":
            return (b["high"][i] + b["low"][i]) / 2
        if name == "hlc3":
            return (b["high"][i] + b["low"][i] + b["close"][i]) / 3
        if name == "ohlc4":
            return (b["open"][i] + b["high"][i] + b["low"][i] + b["close"][i]) / 4
        if name == "hlcc4":
            return (b["high"][i] + b["low"][i] + 2 * b["close"][i]) / 4
        if name == "time":
            return b["time"][i] * 1000
        if name == "time_close":
            t = self.close_time(i)
            return None if t is None else t * 1000
        if name == "bar_index":
            return i
        if name in ("hour", "minute", "dayofweek", "dayofmonth", "month", "year"):
            t = _time.gmtime(b["time"][i] + 19800)          # India time
            return {"hour": t.tm_hour, "minute": t.tm_min, "dayofweek": (t.tm_wday + 1) % 7 + 1, "dayofmonth": t.tm_mday,
                    "month": t.tm_mon, "year": t.tm_year}[name]
        if name == "ta.tr":
            h, lo = b["high"][i], b["low"][i]
            if i == 0:
                return h - lo
            pc = b["close"][i - 1]
            return max(h - lo, abs(h - pc), abs(lo - pc))
        return KeyError

    SERIES = {"open", "high", "low", "close", "volume", "hl2", "hlc3", "ohlc4", "hlcc4", "time", "time_close", "bar_index", "hour", "minute",
              "dayofweek", "dayofmonth", "month", "year", "ta.tr"}

    def name(self, nm, line):
        if self.local is not None and nm in self.local:
            return self.local[nm]
        if nm in self.vars:
            return self.vars[nm]
        if nm in self.SERIES:
            return self.builtin_series(nm, self.i)
        if nm in CONST:
            return CONST[nm]
        if nm == "syminfo.mintick":
            return 0.05
        if nm in PS.NAMES:
            if self.book is None:
                raise PineError(f"'{nm}' needs strategy(\"...\") at the top of the script", line)
            return self.book.value(nm, self.i)
        if nm in PD.NAMES:
            return self.outside(nm)
        if nm == "last_bar_index":
            return self.n - 1
        if nm in ("ta.vwap", "ta.obv"):
            return self.pre(nm)[self.i]
        if nm in ("timeframe.period", "timeframe.multiplier"):
            mins = PS.TF_MINUTES.get(self.tf)
            if nm == "timeframe.multiplier":
                return mins or 1
            return str(mins) if mins else {"1d": "D", "1wk": "W", "1mo": "M"}.get(self.tf, self.tf)
        if nm == "timeframe.isintraday":
            return self.tf not in ("1d", "1wk", "1mo")
        if nm in ("timeframe.isdaily", "timeframe.isweekly", "timeframe.ismonthly"):
            return {"timeframe.isdaily": "1d", "timeframe.isweekly": "1wk", "timeframe.ismonthly": "1mo"}[nm] == self.tf
        if nm in ("syminfo.ticker", "syminfo.tickerid"):
            return self.b.get("sym", "")
        if nm in ("barstate.islast", "barstate.isrealtime"):
            return self.i == self.n - 1
        if nm == "barstate.isfirst":
            return self.i == 0
        if nm == "barstate.isnew":
            return True
        if any(nm.startswith(p) for p in UNSUPPORTED):
            raise PineError(f"'{nm}' is not supported in this app", line)
        raise PineError(f"unknown name '{nm}'", line)

    def outside(self, nm, n=None):
        """A price that is not on this chart: Nifty's, or the stock's daily one."""
        v = self.data.value(nm, self.i, n) if self.data is not None else None
        who = nm.split(".")[0]
        if self.data is None or who in self.data.missing:
            self.warn(f"{who}.* is empty: {'Nifty' if who == 'nifty' else 'the daily'} prices are not stored for this chart yet")
        return v

    def history(self, x):
        off = num(self.ev(x.off))
        if off is None or not 0 <= off < BIG or off != int(off):
            raise PineError("the number inside [ ] must be 0 or a positive whole number", x.line)
        off = int(off)
        tgt = x.x
        if off == 0:
            return self.ev(tgt)
        j = self.i - off
        if j < 0:
            return None
        if tgt.k == "name":
            nm = tgt.name
            if self.local is not None and nm in self.local:
                h = self.lhist.get((self.ctx, nm))
                return h[j] if h is not None else None
            if nm in self.hist or nm in self.vars:
                h = self.hist.get(nm)
                return h[j] if h is not None else None
            if nm in self.SERIES:
                return self.builtin_series(nm, j)
            if nm == "strategy.position_size" and self.book is not None:
                return self.book.sizes[j]
            if nm in PD.NAMES:
                self.outside(nm)
                return self.data.value(nm, j) if self.data is not None else None
            raise PineError(f"unknown name '{nm}'", x.line)
        if tgt.k == "call":
            self.ev(tgt)                     # keep the call's own series going on this candle
            rec = self.st(tgt, lambda: {}).get("_hist", {})
            v = rec.get(j)
            return v[0] if isinstance(v, list) and v else v
        raise PineError("[ ] can follow a name or a function call; put the expression in a variable first", x.line)

    # -- calls
    def argv(self, x, names, need=0):
        pos, kw = x.args
        vals = [self.ev(a) for a in pos]
        if not kw and len(vals) >= need:
            return vals + [None] * (len(names) - len(vals))
        for i, nm in enumerate(names):
            if nm in kw:
                if i < len(vals):
                    raise PineError(f"'{nm}' is given twice", x.line)
                while len(vals) < i:
                    vals.append(None)
                vals.append(self.ev(kw[nm]))
        unknown = [k for k in kw if k not in names]
        if unknown:
            raise PineError(f"{x.fn}() has no argument called '{unknown[0]}'", x.line)
        if len(vals) < need:
            raise PineError(f"{x.fn}() needs {need} argument{'s' if need > 1 else ''}", x.line)
        while len(vals) < len(names):
            vals.append(None)
        return vals

    def call(self, x):
        fn = x.fn
        if fn in self.funcs:
            return self.user_call(x, self.funcs[fn])
        h = HANDLERS.get(fn)
        if h is not None:
            try:
                return h(self, x)
            except PineError as e:
                if e.line is None:
                    e.line = x.line
                raise
        if fn == "na":
            v = self.argv(x, ["x"], 1)[0]
            return isna(v)
        if any(fn.startswith(p) for p in UNSUPPORTED):
            raise PineError(f"{fn}() is not supported in this app", x.line)
        raise PineError(f"unknown function {fn}()", x.line)

    def user_call(self, x, d):
        pos, kw = x.args
        if kw:
            raise PineError(f"call {d.name}() with plain values, without names", x.line)
        if len(pos) != len(d.params):
            raise PineError(f"{d.name}() takes {len(d.params)} value{'s' if len(d.params) != 1 else ''}", x.line)
        vals = [self.ev(a) for a in pos]
        if len(self.ctx) > 30:
            raise PineError("functions call each other too deeply", x.line)
        saved_local, saved_ctx = self.local, self.ctx
        self.local = dict(zip(d.params, vals))
        self.ctx = saved_ctx + (x.id,)
        try:
            return self.block(d.body)
        finally:
            for name, v in self.local.items():
                if (self.ctx, name) in self.kept:
                    self.kept[(self.ctx, name)] = v
                h = self.lhist.get((self.ctx, name))
                if h is None:
                    h = self.lhist[(self.ctx, name)] = [None] * self.n
                h[self.i] = v
            self.local, self.ctx = saved_local, saved_ctx

    def pre(self, nm):
        out = self._pre.get(nm)
        if out is not None:
            return out
        b, n = self.b, self.n
        out = [None] * n
        if nm == "ta.obv":
            acc = 0.0
            for i in range(n):
                if i:
                    d = b["close"][i] - b["close"][i - 1]
                    acc += b["volume"][i] if d > 0 else -b["volume"][i] if d < 0 else 0.0
                out[i] = acc
        else:
            day, pv, vv = None, 0.0, 0.0
            for i in range(n):
                d = int((b["time"][i] + 19800) // 86400)
                if d != day:
                    day, pv, vv = d, 0.0, 0.0
                tp = (b["high"][i] + b["low"][i] + b["close"][i]) / 3
                pv += tp * b["volume"][i]
                vv += b["volume"][i]
                out[i] = pv / vv if vv else tp
        self._pre[nm] = out
        return out

    # -- the session's running VWAP
    def vwap(self, node, src, anchor=None, mult=None):
        """From the start of the day, or from each candle where `anchor` is true; with `mult`, its bands too, as in Pine."""
        st = self.st(node, lambda: {"day": None, "pv": 0.0, "v": 0.0, "p2v": 0.0})
        day = int((self.b["time"][self.i] + 19800) // 86400)
        if anchor or (anchor is None and st["day"] != day):
            st.update(pv=0.0, v=0.0, p2v=0.0)
        st["day"] = day
        vol = self.b["volume"][self.i] or 0.0
        s = num(src)
        if s is None:
            return None if mult is None else [None, None, None]
        st["pv"] += s * vol
        st["v"] += vol
        st["p2v"] += s * s * vol
        out = st["pv"] / st["v"] if st["v"] else s
        if mult is None:
            return out
        dev = mult * math.sqrt(max(0.0, st["p2v"] / st["v"] - out * out)) if st["v"] else 0.0
        return [out, out + dev, out - dev]


def _fmt(v):
    if isinstance(v, float):
        return f"{v:.2f}".rstrip("0").rstrip(".") if abs(v) < 1e12 else str(v)
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def _mark_history(nodes, out):
    """Note the call sites whose results are read back with [n], so their values are kept."""
    def walk(n):
        if isinstance(n, N):
            if n.k == "hist" and n.x.k == "call":
                out.add(n.x.id)
            for v in n.a.values():
                walk(v)
        elif isinstance(n, (list, tuple)):
            for v in n:
                walk(v)
    walk(nodes)


# ---------------------------------------------------------------------------------------------------- built-in functions
HANDLERS = {}


def handler(*names):
    def wrap(f):
        for n in names:
            HANDLERS[n] = f
        return f
    return wrap


@handler("indicator", "study")
def _indicator(r, x):
    a = r.argv(x, ["title", "shorttitle", "overlay", "format", "precision", "scale", "max_bars_back", "timeframe",
                   "timeframe_gaps", "explicit_plot_zorder", "max_lines_count", "max_labels_count",
                   "max_boxes_count", "max_polylines_count", "dynamic_requests", "behind_chart", "calc_bars_count"])
    title, shorttitle, overlay = a[:3]
    if r.i == 0:
        if a[7]:
            r.warn(f"The script's own timeframe ({a[7]}) is not used: it runs on the candles of the chart you are looking at")
        r.meta.update(title=str(title or "My indicator"), short=str(shorttitle or title or ""), overlay=bool(overlay))
    return None


@handler("strategy")
def _strategy(r, x):
    title, shorttitle, overlay = r.argv(x, STRATEGY_ARGS)[:3]
    if r.i == 0:
        r.meta.update(title=str(title or "My setup"), short=str(shorttitle or title or ""), overlay=bool(overlay), strategy=True)
        if any(k in x.args[1] for k in ("pyramiding", "margin_long", "margin_short")):
            r.warn("One position at a time: pyramiding and margin settings are not used")
    return None


STRATEGY_ARGS = ["title", "shorttitle", "overlay", "format", "precision", "scale", "pyramiding", "calc_on_order_fills", "calc_on_every_tick",
                 "max_bars_back", "backtest_fill_limits_assumption", "default_qty_type", "default_qty_value", "initial_capital", "currency",
                 "slippage", "commission_type", "commission_value", "process_orders_on_close", "close_entries_rule", "margin_long",
                 "margin_short", "explicit_plot_zorder", "max_lines_count", "max_labels_count", "max_boxes_count", "calc_bars_count",
                 "risk_free_rate", "use_bar_magnifier", "fill_orders_on_standard_ohlc", "max_polylines_count", "dynamic_requests", "behind_chart"]


def _book(r, x):
    if r.book is None or not r.meta.get("strategy"):
        raise PineError(f"{x.fn}() needs strategy(\"...\") at the top of the script instead of indicator()", x.line)
    return r.book


def _price(v):
    v = num(v)
    return v if v is not None and math.isfinite(v) and v > 0 else None


@handler("strategy.entry", "strategy.order")
def _s_entry(r, x):
    b = _book(r, x)
    a = dict(zip(ENTRY_ARGS, r.argv(x, ENTRY_ARGS, 2)))
    if a["when"] is not None and not truthy(a["when"]):
        return None
    side = {"long": 1, "short": -1, True: 1, False: -1}.get(a["direction"])
    if side is None:
        raise PineError("the direction must be strategy.long or strategy.short", x.line)
    b.entry(r.i, str(a["id"]), side, _price(a["limit"]), _price(a["stop"]))


ENTRY_ARGS = ["id", "direction", "qty", "limit", "stop", "oca_name", "oca_type", "comment", "alert_message", "disable_alert", "when"]
EXIT_ARGS = ["id", "from_entry", "qty", "qty_percent", "profit", "limit", "loss", "stop", "trail_price", "trail_points", "trail_offset",
             "oca_name", "comment", "comment_profit", "comment_loss", "comment_trailing", "alert_message", "alert_profit", "alert_loss",
             "alert_trailing", "disable_alert", "when"]


@handler("strategy.exit")
def _s_exit(r, x):
    b = _book(r, x)
    a = dict(zip(EXIT_ARGS, r.argv(x, EXIT_ARGS, 1)))
    if a["when"] is not None and not truthy(a["when"]):
        return None
    if a["qty"] is not None or (num(a["qty_percent"]) or 100) < 100:
        r.warn("Part exits are taken as one whole exit, at the first level the price reaches")
    b.exit(r.i, str(a["id"]), str(a["from_entry"]) if a["from_entry"] else None, stop=_price(a["stop"]), limit=_price(a["limit"]), loss=_price(a["loss"]), profit=_price(a["profit"]),
           trail_price=_price(a["trail_price"]), trail_points=_price(a["trail_points"]), trail_offset=num(a["trail_offset"]))


@handler("strategy.close", "strategy.close_all")
def _s_close(r, x):
    names = (["id"] if x.fn == "strategy.close" else []) + ["comment", "qty", "qty_percent", "alert_message", "immediately", "disable_alert", "when"]
    a = dict(zip(names, r.argv(x, names)))
    b = _book(r, x)
    if a["when"] is not None and not truthy(a["when"]):
        return None
    if b.t and (x.fn == "strategy.close_all" or a.get("id") in (None, b.t["id"])):
        b.close("the setup's own exit")


@handler("strategy.cancel", "strategy.cancel_all")
def _s_cancel(r, x):
    b = _book(r, x)
    b.cancel(str(r.argv(x, ["id"], 1)[0]) if x.fn == "strategy.cancel" else None)


@handler("strategy.risk.allow_entry_in", "strategy.risk.max_drawdown", "strategy.risk.max_position_size", "strategy.risk.max_intraday_loss",
         "strategy.risk.max_intraday_filled_orders", "strategy.risk.max_cons_loss_days")
def _s_risk(r, x):
    r.warn("strategy.risk settings are not used")


@handler("input", "input.int", "input.float", "input.bool", "input.string", "input.source", "input.color", "input.price", "input.timeframe",
         "input.session", "input.symbol", "input.text_area")
def _input(r, x):
    pos, kw = x.args
    if pos:
        v = r.ev(pos[0])
    elif "defval" in kw:
        v = r.ev(kw["defval"])
    else:
        raise PineError(f"{x.fn}() needs a default value", x.line)
    if r.i == 0 and x.id not in r.inputs:
        title = r.ev(kw["title"]) if "title" in kw else (r.ev(pos[1]) if len(pos) > 1 else x.fn)
        shown = v.css() if isinstance(v, Color) else (round(v, 6) if isinstance(v, float) else v)
        if x.fn == "input.source" or (pos and pos[0].k == "name" and pos[0].name in Run.SERIES):
            shown = pos[0].name if pos and pos[0].k == "name" else shown
        kind = x.fn[6:] or ("source" if pos and pos[0].k == "name" and pos[0].name in Run.SERIES else "bool" if isinstance(v, bool) else
                            "color" if isinstance(v, Color) else "string" if isinstance(v, str) else "float")
        title = str(title)
        same = sum(1 for q in r.inputs.values() if q["key"].split("#")[0] == title)
        row = {"title": title, "key": title + (f"#{same + 1}" if same else ""), "type": kind,
               "value": shown if isinstance(shown, (int, float, str, bool)) else str(shown)}
        for k in ("minval", "maxval", "step", "options", "tooltip", "group"):
            if k in kw:
                row[k] = r.ev(kw[k])
        r.inputs[x.id] = row
        if row["key"] in r.over:
            row["now"] = _given(row, r.over[row["key"]])
    row = r.inputs.get(x.id)
    if row is not None and row.get("now") is not None:
        v = row["now"]
        if row["type"] == "source":
            v = r.builtin_series(v, r.i)
        elif row["type"] == "color":
            v = Color.parse(v)
    if x.fn == "input.int" and isinstance(v, float):
        v = int(v)
    return v


def _given(row, v):
    """A value from the settings box, or None when it does not fit the input (the script's own value is used then)."""
    t = row["type"]
    if t == "bool":
        return v if isinstance(v, bool) else None
    if t in ("int", "float", "price"):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        lo, hi = num(row.get("minval")), num(row.get("maxval"))
        v = max(v, lo) if lo is not None else v
        v = min(v, hi) if hi is not None else v
        return int(v) if t == "int" else float(v)
    if not isinstance(v, str) or len(v) > 200:
        return None
    if t == "source":
        return v if v in ("open", "high", "low", "close", "hl2", "hlc3", "ohlc4", "hlcc4", "volume") else None
    if t == "color":
        return v if re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", v) else None
    return v if not row.get("options") or v in row["options"] else None


def _offset(v):
    v = num(v)
    return int(max(-MAX_BARS, min(MAX_BARS, v))) if v is not None and math.isfinite(v) else 0


def _moved(r, xs, by, what):
    """A list of one value per candle, `by` candles to the right (left when negative). The chart ends at the latest candle."""
    if not by:
        return xs
    if by > 0:
        if any(v is not None for v in xs[-by:]):
            r.warn(f"{what} is moved {by} candles to the right: the part after the latest candle is not drawn")
        return ([None] * by + xs)[:len(xs)]
    return (xs + [None] * -by)[-len(xs):]


def _coloured(r, calls, what):
    """The candles' colours from every bgcolor() or barcolor() of the script: a later one wins where both colour a candle."""
    if not calls:
        return None
    out = [None] * r.n
    for xs, by in calls.values():
        out = [c or was for was, c in zip(out, _moved(r, xs, by, what))]
    return out


@handler("plot")
def _plot(r, x):
    series, title, color, linewidth, style, trackprice, histbase, offset, join, editable, show_last, display = r.argv(
        x, ["series", "title", "color", "linewidth", "style", "trackprice", "histbase", "offset", "join", "editable", "show_last", "display",
            "format", "precision", "force_overlay"], 1)[:12]
    p = r.plots.get(x.id)
    if p is None:
        p = r.plots[x.id] = {"id": f"p{len(r.order) + 1}", "title": str(title or f"Plot {len(r.order) + 1}"), "type": style or "line",
                             "linewidth": int(min(max(num(linewidth) or 1, 1), 20)), "data": [None] * r.n, "colors": [None] * r.n, "line": x.line,
                             "hidden": display == "none"}
        r.order.append(x.id)
    p["offset"] = _offset(offset)                               # as in Pine, the last value counts for every candle
    v = num(series)
    p["data"][r.i] = None if v is None or not math.isfinite(v) else round(float(v), 6)
    p["colors"][r.i] = color.css() if isinstance(color, Color) else None
    return None


@handler("plotshape", "plotchar", "plotarrow")
def _plotshape(r, x):
    if x.fn == "plotchar":
        series, title, char, location, color, offset, text = r.argv(x, ["series", "title", "char", "location", "color", "offset", "text", "textcolor",
                                                                        "editable", "size", "show_last", "display", "format", "precision",
                                                                        "force_overlay"], 1)[:7]
        style = "circle"
    elif x.fn == "plotarrow":
        series, title, colorup, colordown, offset = r.argv(x, ["series", "title", "colorup", "colordown", "offset", "minheight", "maxheight", "editable",
                                                               "show_last", "display", "format", "precision", "force_overlay"], 1)[:5]
        v, at = num(series), r.i + _offset(offset)
        name = title if isinstance(title, str) and title else "Arrow"
        r.signal(x, "shape", f"{name} up", bool(v and v > 0), "up")
        r.signal(x, "shape", f"{name} down", bool(v and v < 0), "down")
        if v and 0 <= at < r.n:
            r.shapes.append({"i": at, "position": "belowBar" if v > 0 else "aboveBar", "shape": "arrowUp" if v > 0 else "arrowDown",
                             "color": (colorup if v > 0 else colordown).css() if isinstance(colorup if v > 0 else colordown, Color) else
                             ("#089981" if v > 0 else "#F23645"), "text": ""})
        return None
    else:
        series, title, style, location, color, offset, text = r.argv(x, ["series", "title", "style", "location", "color", "offset", "text", "textcolor",
                                                                         "editable", "size", "show_last", "display", "format", "precision",
                                                                         "force_overlay"], 1)[:7]
    r.signal(x, "shape", next((t for t in (title, text) if isinstance(t, str) and t.strip()), ""), truthy(series))
    at = r.i + _offset(offset)
    if truthy(series) and len(r.shapes) < 5000 and 0 <= at < r.n:
        r.shapes.append({"i": at, "position": location or ("aboveBar" if (style or "") == "arrowDown" else "belowBar"),
                         "shape": style or "circle", "color": color.css() if isinstance(color, Color) else "#2962FF",
                         "text": str(text) if isinstance(text, str) else ""})
    return None


@handler("hline")
def _hline(r, x):
    price, title, color, linestyle, linewidth = r.argv(x, ["price", "title", "color", "linestyle", "linewidth", "editable", "display"], 1)[:5]
    v = num(price)
    if v is not None and math.isfinite(v):
        r.hlines[x.id] = {"price": float(v), "title": str(title or ""), "color": color.css() if isinstance(color, Color) else "#787B86",
                          "style": linestyle or "dashed"}
    return None


@handler("bgcolor")
def _bgcolor(r, x):
    color, offset = r.argv(x, ["color", "offset", "editable", "show_last", "title", "display", "force_overlay"], 1)[:2]
    c = r.bg.setdefault(x.id, [[None] * r.n, 0])
    c[0][r.i], c[1] = color.css() if isinstance(color, Color) else None, _offset(offset)
    return None


@handler("barcolor")
def _barcolor(r, x):
    color, offset = r.argv(x, ["color", "offset", "editable", "show_last", "title", "display"], 1)[:2]
    c = r.barc.setdefault(x.id, [[None] * r.n, 0])
    c[0][r.i], c[1] = color.css() if isinstance(color, Color) else None, _offset(offset)
    return None


@handler("alertcondition")
def _alertcondition(r, x):
    on, title, message = r.argv(x, ["condition", "title", "message"], 1)
    r.signal(x, "alert", next((t for t in (title, message) if isinstance(t, str) and t.strip()), ""), truthy(on))
    return None


@handler("fill", "alert", "max_bars_back", "library")
def _skip(r, x):
    if x.fn == "fill":
        r.warn("fill() is not drawn yet; the lines it fills between are")
    return None


@handler("color.new")
def _color_new(r, x):
    c, transp = r.argv(x, ["color", "transp"], 1)[:2]
    if not isinstance(c, Color):
        return None
    t = num(transp) or 0
    return Color(c.r, c.g, c.b, max(0.0, min(1.0, 1 - t / 100)))


@handler("color.rgb")
def _color_rgb(r, x):
    red, green, blue, transp = r.argv(x, ["red", "green", "blue", "transp"], 3)[:4]
    if any(num(v) is None for v in (red, green, blue)):
        return None
    return Color(num(red), num(green), num(blue), max(0.0, min(1.0, 1 - (num(transp) or 0) / 100)))


@handler("nz")
def _nz(r, x):
    v, rep = r.argv(x, ["source", "replacement"], 1)[:2]
    return (rep if rep is not None else 0) if isna(v) else v


@handler("fixnan")
def _fixnan(r, x):
    v = r.argv(x, ["source"], 1)[0]
    st = r.st(x, lambda: {"last": None})
    if not isna(v):
        st["last"] = v
    return st["last"]


@handler("str.tostring")
def _tostring(r, x):
    v = r.argv(x, ["value", "format"], 1)[0]
    return "NaN" if v is None else _fmt(v)


def _m1(f):
    def h(r, x):
        v = num(r.argv(x, ["x"], 1)[0])
        if v is None:
            return None
        try:
            return f(v)
        except (ValueError, OverflowError):
            return None
    return h


for _n, _f in {"math.abs": abs, "math.sqrt": math.sqrt, "math.log": math.log, "math.log10": math.log10, "math.exp": math.exp,
               "math.floor": lambda v: int(math.floor(v)), "math.ceil": lambda v: int(math.ceil(v)),
               "math.sign": lambda v: (v > 0) - (v < 0), "math.tan": math.tan, "math.sin": math.sin, "math.cos": math.cos,
               "math.atan": math.atan, "math.todegrees": math.degrees, "math.toradians": math.radians}.items():
    HANDLERS[_n] = _m1(_f)


@handler("math.round")
def _round(r, x):
    v, p = r.argv(x, ["number", "precision"], 1)[:2]
    v = num(v)
    if v is None or not math.isfinite(v):
        return None
    if p is None:
        return int(math.floor(v + 0.5))
    return round(v, int(num(p) or 0))


@handler("math.pow")
def _pow(r, x):
    a, b = (num(v) for v in r.argv(x, ["base", "exponent"], 2)[:2])
    if a is None or b is None:
        return None
    try:
        v = float(a) ** b
        return v if isinstance(v, float) else None          # a negative number to a fraction is not a real number
    except (OverflowError, ZeroDivisionError, ValueError):
        return None


@handler("math.max", "math.min", "math.avg")
def _maxmin(r, x):
    pos, _ = x.args
    vals = [num(r.ev(a)) for a in pos]
    if not vals:
        raise PineError(f"{x.fn}() needs values", x.line)
    if any(v is None for v in vals):
        return None
    return max(vals) if x.fn == "math.max" else min(vals) if x.fn == "math.min" else sum(vals) / len(vals)


@handler("math.sum")
def _msum(r, x):
    src, n = r.argv(x, ["source", "length"], 2)[:2]
    s = r.series(x)
    s.push(num(src))
    w = s.window(_len(n))
    return sum(w) if w else None


@handler(*PD.CALLS)
def _outside(r, x):
    n = _len(r.argv(x, ["length"], 1)[0])
    v = r.outside(x.fn, n)
    return truthy(v) if x.fn == "daily.narrowest" else v


@handler("ta.sma")
def _ta_sma(r, x):
    src, n = r.argv(x, ["source", "length"], 2)[:2]
    s = r.series(x)
    s.push(num(src))
    return _sma(s, _len(n))


@handler("ta.ema", "ta.rma")
def _ta_ema(r, x):
    src, n = r.argv(x, ["source", "length"], 2)[:2]
    n = _len(n)
    a = r.st(x, lambda: Avg(n, (2 / (n + 1)) if x.fn == "ta.ema" else 1 / n, ema=x.fn == "ta.ema"))
    return a.push(num(src))


@handler("ta.wma")
def _ta_wma(r, x):
    src, n = r.argv(x, ["source", "length"], 2)[:2]
    s = r.series(x)
    s.push(num(src))
    return _wma(s, _len(n))


def _wma(s, n):
    w = s.window(n)
    if not w:
        return None
    den = n * (n + 1) / 2
    return sum(v * (k + 1) for k, v in enumerate(w)) / den


@handler("ta.hma")
def _ta_hma(r, x):
    src, n = r.argv(x, ["source", "length"], 2)[:2]
    n = _len(n)
    st = r.st(x, lambda: {"a": Series(), "b": Series(), "d": Series()})
    v = num(src)
    st["a"].push(v)
    st["b"].push(v)
    wa, wb = _wma(st["a"], max(1, n // 2)), _wma(st["b"], n)
    st["d"].push(None if wa is None or wb is None else 2 * wa - wb)
    return _wma(st["d"], max(1, int(math.floor(math.sqrt(n) + 0.5))))


@handler("ta.vwma")
def _ta_vwma(r, x):
    src, n = r.argv(x, ["source", "length"], 2)[:2]
    n = _len(n)
    st = r.st(x, lambda: {"pv": Series(), "v": Series()})
    v, vol = num(src), r.b["volume"][r.i]
    st["pv"].push(None if v is None else v * vol)
    st["v"].push(vol)
    a, b = st["pv"].window(n), st["v"].window(n)
    return sum(a) / sum(b) if a and b and sum(b) else None


@handler("ta.rsi")
def _ta_rsi(r, x):
    src, n = r.argv(x, ["source", "length"], 2)[:2]
    n = _len(n)
    st = r.st(x, lambda: {"prev": None, "up": Avg(n, 1 / n), "dn": Avg(n, 1 / n)})
    v = num(src)
    prev, st["prev"] = st["prev"], v
    if v is None or prev is None:
        return None
    ch = v - prev
    up, dn = st["up"].push(max(ch, 0.0)), st["dn"].push(max(-ch, 0.0))
    if up is None or dn is None:
        return None
    if dn == 0:
        return 100.0 if up > 0 else 50.0
    return 100 - 100 / (1 + up / dn)


@handler("ta.atr")
def _ta_atr(r, x):
    n = _len(r.argv(x, ["length"], 1)[0])
    a = r.st(x, lambda: Avg(n, 1 / n))
    return a.push(r.builtin_series("ta.tr", r.i))


@handler("ta.tr")
def _ta_tr(r, x):
    return r.builtin_series("ta.tr", r.i)


@handler("ta.stdev", "ta.dev", "ta.variance")
def _ta_stdev(r, x):
    src, n, biased = r.argv(x, ["source", "length", "biased"], 2)[:3]
    s = r.series(x)
    s.push(num(src))
    w = s.window(_len(n))
    if not w:
        return None
    m = sum(w) / len(w)
    if x.fn == "ta.dev":
        return sum(abs(v - m) for v in w) / len(w)
    if biased is False and len(w) < 2:
        return None                                        # one value has no sample deviation
    var = sum((v - m) ** 2 for v in w) / (len(w) - (biased is False))
    return var if x.fn == "ta.variance" else math.sqrt(var)


@handler("ta.highest", "ta.lowest")
def _ta_hl(r, x):
    pos, kw = x.args
    if len(pos) + len(kw) == 1:
        src = r.builtin_series("high" if x.fn == "ta.highest" else "low", r.i)
        n = r.ev(pos[0]) if pos else r.ev(kw["length"])
    else:
        src, n = r.argv(x, ["source", "length"], 2)[:2]
    s = r.series(x)
    s.push(num(src))
    w = s.window(_len(n))
    return (max(w) if x.fn == "ta.highest" else min(w)) if w else None


@handler("ta.highestbars", "ta.lowestbars")
def _ta_hlbars(r, x):
    pos, kw = x.args
    if len(pos) + len(kw) == 1:
        src = r.builtin_series("high" if x.fn == "ta.highestbars" else "low", r.i)
        n = r.ev(pos[0]) if pos else r.ev(kw["length"])
    else:
        src, n = r.argv(x, ["source", "length"], 2)[:2]
    s = r.series(x)
    s.push(num(src))
    w = s.window(_len(n))
    if not w:
        return None
    k = (w.index(max(w)) if x.fn == "ta.highestbars" else w.index(min(w)))
    return -(len(w) - 1 - k)


@handler("ta.change", "ta.mom")
def _ta_change(r, x):
    src, n = r.argv(x, ["source", "length"], 1)[:2]
    n = 1 if n is None else _len(n)
    s = r.series(x)
    s.push(num(src) if not isinstance(src, bool) else src)
    a, b = s.back(0), s.back(n)
    if isinstance(a, bool) or isinstance(b, bool):
        return None if b is None else a != b
    if a is None or b is None:
        return None
    return a - b


@handler("ta.roc")
def _ta_roc(r, x):
    src, n = r.argv(x, ["source", "length"], 2)[:2]
    s = r.series(x)
    s.push(num(src))
    a, b = s.back(0), s.back(_len(n))
    return None if a is None or not b else 100 * (a - b) / b


@handler("ta.crossover", "ta.crossunder", "ta.cross")
def _ta_cross(r, x):
    a, b = r.argv(x, ["source1", "source2"], 2)[:2]
    st = r.st(x, lambda: {"pa": None, "pb": None})
    a, b = num(a), num(b)
    pa, pb = st["pa"], st["pb"]
    st["pa"], st["pb"] = a, b
    if None in (a, b, pa, pb):
        return False
    up = a > b and pa <= pb
    dn = a < b and pa >= pb
    return up if x.fn == "ta.crossover" else dn if x.fn == "ta.crossunder" else (up or dn)


@handler("ta.rising", "ta.falling")
def _ta_rising(r, x):
    src, n = r.argv(x, ["source", "length"], 2)[:2]
    n = _len(n)
    s = r.series(x)
    s.push(num(src))
    w = s.window(n + 1)
    if not w:
        return False
    cur, before = w[-1], w[:-1]
    return cur > max(before) if x.fn == "ta.rising" else cur < min(before)


@handler("ta.barssince")
def _ta_barssince(r, x):
    c = truthy(r.argv(x, ["condition"], 1)[0])
    st = r.st(x, lambda: {"n": None})
    if c:
        st["n"] = 0
    elif st["n"] is not None:
        st["n"] += 1
    return st["n"]


@handler("ta.valuewhen")
def _ta_valuewhen(r, x):
    c, src, occ = r.argv(x, ["condition", "source", "occurrence"], 3)[:3]
    st = r.st(x, lambda: [])
    if truthy(c):
        st.append(src)
        if len(st) > 500:
            del st[:-500]
    k = int(num(occ) or 0)
    return st[-1 - k] if len(st) > k else None


@handler("ta.cum")
def _ta_cum(r, x):
    v = num(r.argv(x, ["source"], 1)[0])
    st = r.st(x, lambda: {"s": 0.0})
    if v is not None:
        st["s"] += v
    return st["s"]


@handler("ta.macd")
def _ta_macd(r, x):
    src, f, s, sig = r.argv(x, ["source", "fastlen", "slowlen", "siglen"], 4)[:4]
    f, s, sig = _len(f), _len(s), _len(sig)
    st = r.st(x, lambda: {"f": Avg(f, 2 / (f + 1), True), "s": Avg(s, 2 / (s + 1), True), "g": Avg(sig, 2 / (sig + 1), True)})
    v = num(src)
    a, b = st["f"].push(v), st["s"].push(v)
    m = None if a is None or b is None else a - b
    g = st["g"].push(m) if m is not None else None
    if m is None or g is None:
        return [m, None, None]
    return [m, g, m - g]


@handler("ta.bb")
def _ta_bb(r, x):
    src, n, mult = r.argv(x, ["series", "length", "mult"], 3)[:3]
    s = r.series(x)
    s.push(num(src))
    w = s.window(_len(n))
    if not w:
        return [None, None, None]
    m = sum(w) / len(w)
    sd = math.sqrt(sum((v - m) ** 2 for v in w) / len(w))
    k = num(mult) or 2
    return [m, m + k * sd, m - k * sd]


@handler("ta.stoch")
def _ta_stoch(r, x):
    src, hi, lo, n = r.argv(x, ["source", "high", "low", "length"], 4)[:4]
    n = _len(n)
    st = r.st(x, lambda: {"h": Series(), "l": Series()})
    st["h"].push(num(hi))
    st["l"].push(num(lo))
    h, l, v = st["h"].window(n), st["l"].window(n), num(src)
    if not h or not l or v is None:
        return None
    hh, ll = max(h), min(l)
    return None if hh == ll else 100 * (v - ll) / (hh - ll)


@handler("ta.cci")
def _ta_cci(r, x):
    src, n = r.argv(x, ["source", "length"], 2)[:2]
    s = r.series(x)
    s.push(num(src))
    w = s.window(_len(n))
    if not w:
        return None
    m = sum(w) / len(w)
    md = sum(abs(v - m) for v in w) / len(w)
    return None if md == 0 else (w[-1] - m) / (0.015 * md)


@handler("ta.mfi")
def _ta_mfi(r, x):
    src, n = r.argv(x, ["series", "length"], 2)[:2]
    n = _len(n)
    st = r.st(x, lambda: {"prev": None, "pos": Series(), "neg": Series()})
    v, vol = num(src), r.b["volume"][r.i]
    prev, st["prev"] = st["prev"], v
    if v is None or prev is None:
        st["pos"].push(None)
        st["neg"].push(None)
        return None
    st["pos"].push(v * vol if v > prev else 0.0)
    st["neg"].push(v * vol if v < prev else 0.0)
    p, q = st["pos"].window(n), st["neg"].window(n)
    if not p or not q:
        return None
    sp, sq = sum(p), sum(q)
    return 100.0 if sq == 0 else 100 - 100 / (1 + sp / sq)


@handler("ta.vwap")
def _ta_vwap(r, x):
    src, anchor, mult = r.argv(x, ["source", "anchor", "stdev_mult"], 1)
    given = len(x.args[0]) > 1 or "anchor" in x.args[1]
    return r.vwap(x, src, truthy(anchor) if given else None, num(mult))


@handler("ta.supertrend")
def _ta_supertrend(r, x):
    factor, n = r.argv(x, ["factor", "atrPeriod"], 2)[:2]
    n, factor = _len(n, "atrPeriod"), num(factor) or 3
    st = r.st(x, lambda: {"atr": Avg(n, 1 / n), "up": None, "dn": None, "dir": 1, "st": None, "pc": None})
    i, b = r.i, r.b
    atr = st["atr"].push(r.builtin_series("ta.tr", i))
    c = b["close"][i]
    pc, st["pc"] = st["pc"], c
    if atr is None:
        return [None, None]
    mid = (b["high"][i] + b["low"][i]) / 2
    up, dn = mid + factor * atr, mid - factor * atr          # Pine: upper band above price, lower band below
    pu, pd_ = st["up"], st["dn"]
    if pd_ is not None and pc is not None:
        dn = dn if (dn > pd_ or pc < pd_) else pd_
    if pu is not None and pc is not None:
        up = up if (up < pu or pc > pu) else pu
    prev_st = st["st"]
    if prev_st is None:
        d = 1
    elif prev_st == pu:
        d = -1 if c > up else 1
    else:
        d = 1 if c < dn else -1
    val = dn if d == -1 else up
    st.update(up=up, dn=dn, dir=d, st=val)
    return [val, d]


@handler("ta.dmi")
def _ta_dmi(r, x):
    dl, smooth = r.argv(x, ["diLength", "adxSmoothing"], 2)[:2]
    dl, smooth = _len(dl), _len(smooth)
    st = r.st(x, lambda: {"tr": Avg(dl, 1 / dl), "p": Avg(dl, 1 / dl), "m": Avg(dl, 1 / dl), "adx": Avg(smooth, 1 / smooth)})
    i, b = r.i, r.b
    if i == 0:
        return [None, None, None]
    up, dn = b["high"][i] - b["high"][i - 1], b["low"][i - 1] - b["low"][i]
    pdm = up if (up > dn and up > 0) else 0.0
    mdm = dn if (dn > up and dn > 0) else 0.0
    tr = st["tr"].push(r.builtin_series("ta.tr", i))
    p, m = st["p"].push(pdm), st["m"].push(mdm)
    if not tr or p is None or m is None:
        return [None, None, None]
    pdi, mdi = 100 * p / tr, 100 * m / tr
    dx = 0.0 if pdi + mdi == 0 else 100 * abs(pdi - mdi) / (pdi + mdi)
    return [pdi, mdi, st["adx"].push(dx)]


@handler("ta.pivothigh", "ta.pivotlow")
def _ta_pivot(r, x):
    pos, kw = x.args
    if len(pos) + len(kw) == 2:
        src = r.builtin_series("high" if x.fn == "ta.pivothigh" else "low", r.i)
        left, right = (r.ev(a) for a in pos) if len(pos) == 2 else (r.ev(kw.get("leftbars")), r.ev(kw.get("rightbars")))
    else:
        src, left, right = r.argv(x, ["source", "leftbars", "rightbars"], 3)[:3]
    left, right = _len(left, "leftbars"), _len(right, "rightbars")
    s = r.series(x)
    s.push(num(src))
    w = s.window(left + right + 1)
    if not w:
        return None
    c = w[left]
    others = w[:left] + w[left + 1:]
    if x.fn == "ta.pivothigh":
        return c if all(c > v for v in w[:left]) and all(c >= v for v in w[left + 1:]) else None
    return c if all(c < v for v in w[:left]) and all(c <= v for v in w[left + 1:]) else None


@handler("ta.linreg")
def _ta_linreg(r, x):
    src, n, off = r.argv(x, ["source", "length", "offset"], 2)[:3]
    n = _len(n)
    s = r.series(x)
    s.push(num(src))
    w = s.window(n)
    if not w:
        return None
    xs = range(n)
    mx, my = (n - 1) / 2, sum(w) / n
    den = sum((k - mx) ** 2 for k in xs)
    slope = sum((k - mx) * (v - my) for k, v in zip(xs, w)) / den if den else 0.0
    icpt = my - slope * mx
    return icpt + slope * (n - 1 - int(num(off) or 0))


@handler("ta.correlation")
def _ta_corr(r, x):
    a, b, n = r.argv(x, ["source1", "source2", "length"], 3)[:3]
    n = _len(n)
    st = r.st(x, lambda: {"a": Series(), "b": Series()})
    st["a"].push(num(a))
    st["b"].push(num(b))
    wa, wb = st["a"].window(n), st["b"].window(n)
    if not wa or not wb:
        return None
    ma, mb = sum(wa) / n, sum(wb) / n
    cov = sum((p - ma) * (q - mb) for p, q in zip(wa, wb))
    va, vb = sum((p - ma) ** 2 for p in wa), sum((q - mb) ** 2 for q in wb)
    return None if va == 0 or vb == 0 else cov / math.sqrt(va * vb)


# ---------------------------------------------------------------------------------------------------- entry points
UNSUPPORTED_LINES = [
    (re.compile(r"\brequest\.\w+"), "request.* (other symbols or timeframes)"),
    (re.compile(r"\b(?:line|label|box|table|polyline|linefill|chart\.point)\.\w+"), "drawings (lines, labels, boxes, tables)"),
    (re.compile(r"\b(?:array|matrix|map)\.\w+|\barray<|\bmatrix<|\bmap<"), "arrays, matrices and maps"),
    (re.compile(r"^\s*(?:method|type|enum|import|export)\b"), "methods, types, enums and imports"),
    (re.compile(r"\bswitch\b"), "switch"),
]


def version(src):
    """The script's Pine version from its //@version= line (5 when there is none)."""
    m = re.search(r"//\s*@version\s*=\s*(\d+)", src or "")
    return int(m.group(1)) if m else 5


def _code(line):
    """A line without its comment and with the words inside its quotes left out: a title is not code."""
    return re.sub(r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'""", '""', _strip_comment(line))


def unsupported(src):
    """Every line that uses something this app cannot run, as one message ('' when there is none)."""
    found = []
    for no, line in enumerate((src or "").replace("\r\n", "\n").split("\n"), 1):
        body = _code(line)
        for rx, what in UNSUPPORTED_LINES:
            if rx.search(body):
                found.append(f"line {no} ({what})")
                break
    if not found:
        return ""
    more = f" and {len(found) - 8} more" if len(found) > 8 else ""
    return "These lines use what is not supported in this app: " + ", ".join(found[:8]) + more + ". The rest of Pine v5 and v6 runs."


def _version_problem(src):
    v = version(src)
    if v < 5:
        return (f"This is Pine Script version {v}. The app runs versions 5 and 6: convert the script first "
                "(TradingView's editor converts it: More, then Convert code to v5 or v6).")
    if v > 6:
        return f"This is Pine Script version {v}; the app runs versions 5 and 6."
    return ""


def check(src):
    """Problems with a script before running it: [] when it reads fine, else ["line 3: ..."]."""
    vp = _version_problem(src) or unsupported(src)
    if vp:
        return [vp]
    try:
        tree = parse(src)
    except PineError as e:
        return [e.text()]
    except RecursionError:
        return ["the script is nested too deeply"]
    if is_strategy(src):
        if not _calls(tree, "strategy.entry", "strategy.order"):
            return ["the setup never enters a trade: add strategy.entry(\"Long\", strategy.long)"]
        return []
    if not any(_calls(tree, "plot", "plotshape", "plotchar", "plotarrow", "hline", "bgcolor", "barcolor", "alertcondition")):
        return ["the script draws nothing: add plot(), plotshape(), hline() or bgcolor()"]
    return []


def signal_calls(src):
    """How many alertcondition() calls and how many markers (plotshape, plotchar, plotarrow) a script has."""
    try:
        tree = parse(src)
    except (PineError, RecursionError):
        return {"alerts": 0, "shapes": 0}
    return {"alerts": len(_calls(tree, "alertcondition")), "shapes": len(_calls(tree, "plotshape", "plotchar", "plotarrow"))}


def _calls(tree, *names):
    out = []

    def walk(n):
        if isinstance(n, N):
            if n.k == "call" and n.fn in names:
                out.append(n)
            for v in n.a.values():
                walk(v)
        elif isinstance(n, (list, tuple)):
            for v in n:
                walk(v)
    walk(tree)
    return out


def bars_from(candles, sym=""):
    """{"open": [...], ...} from the chart's candle list (oldest first)."""
    if not isinstance(candles, list) or not candles:
        raise PineError("there are no candles to run the script on")
    candles = candles[-MAX_BARS:]
    out = {k: [] for k in ("time", "open", "high", "low", "close", "volume")}
    for c in candles:
        try:
            t, o, h, l, cl = int(c["time"]), float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"])
            v = float(c.get("volume") or 0)
        except (KeyError, TypeError, ValueError):
            raise PineError("a candle is missing its time or prices")
        if not all(math.isfinite(z) for z in (o, h, l, cl, v)):
            raise PineError("a candle has a price that is not a number")
        for k, z in zip(("time", "open", "high", "low", "close", "volume"), (t, o, h, l, cl, v)):
            out[k].append(z)
    out["sym"] = sym
    return out


def is_strategy(src):
    """The script is a trade setup (strategy()), not only an indicator."""
    return any(re.search(r"(?<![\w.])strategy\s*\(", _code(ln)) for ln in (src or "").split("\n"))


def _latest(r):
    """What the script says on its last candle: {"signals": [...], "lines": [...]}.
    signals: each alertcondition() and marker, {"kind", "title", "now", "for"}: true on the last candle, and for how many
    candles in a row up to it. lines: each plot() by a name of its own, with its last two values where they were worked
    out (an offset only moves the drawing)."""
    signals = []
    for s in r.signals.values():
        n = 0
        while n < r.n and s["on"][r.n - 1 - n]:
            n += 1
        signals.append({"kind": s["kind"], "title": s["title"] or f"{'Alert' if s['kind'] == 'alert' else 'Marker'} on line {s['line']}", "now": n > 0, "for": n})
    lines, seen = [], {}
    for pid in r.order:
        p = r.plots[pid]
        k = seen[p["title"]] = seen.get(p["title"], 0) + 1
        lines.append({"name": p["title"] if k == 1 else f"{p['title']} ({k})", "last": ([None, None] + p["data"][-2:])[-2:]})
    return {"signals": signals, "lines": lines, "levels": [h["price"] for h in r.hlines.values()]}


def run(src, candles, tf="", sym="", smart=True, cost=0.0, inputs=None, data=None, now=None, latest=False):
    """Run a script on the chart's candles. Returns what to draw:
    {"ok", "title", "overlay", "inputs", "plots": [{"id", "title", "type", "color", "colors", "linewidth", "data"}], "shapes": [...],
     "hlines": [...], "bgcolors", "barcolors", "times", "warnings"} or {"ok": False, "error": "line 4: ..."}.
    With `now` (seconds), a last candle that has not closed by then gives a setup no new signal.
    With `latest`, the answer also has "latest": what the script says on the last candle (_latest)."""
    vp = _version_problem(src) or unsupported(src)
    if vp:
        return {"ok": False, "error": vp, "version": version(src)}
    try:
        tree = parse(src)
        bars = bars_from(candles, sym)
        r = Run(tree, bars, tf)
        r.lazy = version(src) >= 6
        r.over = inputs if isinstance(inputs, dict) else {}
        r.data = (data or PD.Data(sym, tf, PS.TF_MINUTES.get(tf))).over(bars["time"])
        if is_strategy(src):
            r.book = PS.Book(bars, tf, smart, cost)
            ends = r.close_time(r.n - 1)
            r.book.forming = now is not None and ends is not None and now < ends
        _mark_history(tree, r.hist_needed)
        r.execute()
    except PineError as e:
        return {"ok": False, "error": e.text()}
    except RecursionError:
        return {"ok": False, "error": "the script is nested too deeply"}
    except OverflowError:
        return {"ok": False, "error": "a number in the script became too large"}
    extra = {"latest": _latest(r)} if latest else {}
    plots = []
    for pid in r.order:
        p = r.plots[pid]
        by, cols = p.pop("offset"), p.pop("colors")
        what = f'"{p["title"]}"'
        p["data"], cols = _moved(r, p["data"], by, what), _moved(r, cols, by, what)
        named = [c for c in cols if c]
        p["color"] = named[-1] if named else "rgba(41,98,255,1)"
        p["colors"] = cols if len(set(named)) > 1 else None
        p.pop("line", None)
        plots.append(p)
    if r.book is None and not plots and not r.shapes and not r.hlines and not r.bg and not r.barc and not any(latest or s["kind"] == "alert" for s in r.signals.values()):
        return {"ok": False, "error": "the script ran but drew nothing: add plot(), plotshape(), hline() or bgcolor()"}
    if r.book is not None:
        extra["strategy"] = r.book.result()
        if r.book.skipped_shorts:
            r.warn("Short trades are left out on a daily chart: shares cannot be sold short overnight on NSE")
    return {**extra, "ok": True, "title": r.meta["title"], "short": r.meta.get("short") or r.meta["title"], "overlay": r.meta["overlay"],
            "inputs": list(r.inputs.values()), "plots": plots, "shapes": r.shapes, "hlines": list(r.hlines.values()),
            "bgcolors": _coloured(r, r.bg, "bgcolor()"), "barcolors": _coloured(r, r.barc, "barcolor()"), "times": bars["time"], "warnings": r.warnings, "bars": r.n, "version": version(src)}


EXAMPLE = """//@version=5
indicator("EMA cross with RSI filter", overlay=true)
fast = input.int(9, "Fast EMA")
slow = input.int(21, "Slow EMA")
f = ta.ema(close, fast)
s = ta.ema(close, slow)
r = ta.rsi(close, 14)
plot(f, "Fast", color=color.new(color.blue, 0), linewidth=2)
plot(s, "Slow", color=color.orange)
buy = ta.crossover(f, s) and r > 50
sell = ta.crossunder(f, s) and r < 50
plotshape(buy, "Buy", shape.triangleup, location.belowbar, color.green, text="B")
plotshape(sell, "Sell", shape.triangledown, location.abovebar, color.red, text="S")
"""
