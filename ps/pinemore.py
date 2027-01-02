"""The larger half of Pine Script versions 5 and 6 for ps/pine.py: arrays, maps, matrices, your own types and enums, the
drawings (line, label, box, table, linefill, polyline, chart.point), text and time functions, more ta.*, and request.security.

A value of one of these kinds is an Obj: Pine passes it by reference, so two names can stand for one line. The functions are
registered in pine.HANDLERS under their full name, "array.push"; `a.push(1)` finds the same one (Run.method).

Drawings are kept as in Pine: at most 50 lines, labels, boxes and polylines unless indicator() asks for more (500 at the
most), the oldest going first. What is left after the last candle is what the chart shows."""
import bisect
import calendar
import datetime
import math
import re
import contextvars
import time as _time
import zoneinfo

from . import pine as P
from . import pinedata as PD
from . import pinestrat as PS
from .pine import CONST, HANDLERS, Color, PineError, handler, isna, num, truthy

MOST_ITEMS = 100_000
IST = 19800
ZONE = zoneinfo.ZoneInfo("Asia/Kolkata")
OPEN = 9 * 60 + 15                          # NSE's day begins, in minutes
NONE = object()                             # "no such thing", where None means na


class Obj:
    kind = ""
    __slots__ = ("f",)

    def __init__(self, **f):
        self.f = f


class Arr(Obj):
    kind = "array"
    __slots__ = ("v",)

    def __init__(self, v=()):
        self.v = list(v)


class Map(Obj):
    kind = "map"
    __slots__ = ("v",)

    def __init__(self, v=()):
        self.v = dict(v)


class Mat(Obj):
    kind = "matrix"
    __slots__ = ("v", "wide")

    def __init__(self, rows=(), wide=0):
        self.v = [list(q) for q in rows]
        self.wide = len(self.v[0]) if self.v else wide


class Own(Obj):
    """A value of a type the script made."""
    __slots__ = ("of",)

    def __init__(self, of, f):
        self.of, self.f = of, f


class Draw(Obj):
    __slots__ = ("kind",)

    def __init__(self, kind, **f):
        self.kind, self.f = kind, f


class Point(Obj):
    kind = "chart.point"
    __slots__ = ()


class Ref:
    """What plot() and hline() give, for fill()."""
    __slots__ = ("id",)

    def __init__(self, id_):
        self.id = id_


class EnumItem:
    __slots__ = ("of", "name", "title")

    def __init__(self, of, name, title):
        self.of, self.name, self.title = of, name, str(title)


def kind(v):
    return v.of if isinstance(v, Own) else v.kind if isinstance(v, Obj) else None


def fits(v, k):
    """Can `v` be given to a parameter declared as `k`? Used only to choose between functions of the same name."""
    if k is None or isna(v):
        return True
    if isinstance(v, Obj):
        return kind(v) == k
    if isinstance(v, EnumItem):
        return v.of == k
    if isinstance(v, bool):
        return k == "bool"
    if isinstance(v, (int, float)):
        return k in ("float", "int") and (k == "float" or isinstance(v, int))
    return k == ("string" if isinstance(v, str) else "color" if isinstance(v, Color) else None)


def field(obj, name, line):
    if obj is None:
        raise PineError(f"'.{name}' is read from a value that is na (empty)", line)
    if not isinstance(obj, (Own, Point)) or name not in obj.f:
        raise PineError(f"there is no field '{name}' here", line)
    return obj.f[name]


def pairs(v, line):
    if isinstance(v, Arr):
        return list(enumerate(v.v))
    if isinstance(v, Map):
        return list(v.v.items())
    if isinstance(v, Mat):
        return [(i, Arr(q)) for i, q in enumerate(v.v)]
    raise PineError("'for ... in' needs an array, a map or a matrix", line)


def bind(r, x, names):
    """Only the arguments that were given, by name: an na that was given is not the same as nothing."""
    pos, kw = x.args
    if len(pos) > len(names):
        raise PineError(f"{x.fn}() takes at most {len(names)} arguments", x.line)
    bad = [k for k in kw if k not in names]
    if bad:
        raise PineError(f"{x.fn}() has no argument called '{bad[0]}'", x.line)
    out = {n: r.ev(a) for n, a in zip(names, pos)}
    out.update((k, r.ev(v)) for k, v in kw.items())
    return out


def whole(v, what="the number"):
    v = num(v)
    if v is None or not math.isfinite(v):
        raise PineError(f"{what} is na (empty)")
    return int(v)


# ---------------------------------------------------------------------------------------------------- your own types
def make(r, x, t, name):
    names = [f[0] for f in t.fields]
    if name == "new":
        given = bind(r, x, names)
        for f, _, default in t.fields:
            if f not in given:
                given[f] = r.ev(default) if default is not None else None
        return Own(t.name, {f: given[f] for f in names})
    if name == "copy":
        v = r.argv(x, ["object"], 1)[0]
        return None if v is None else Own(v.of, dict(v.f))
    raise PineError(f"{t.name} has no {name}()", x.line)


# ---------------------------------------------------------------------------------------------------- arrays
def _arr(v):
    if not isinstance(v, Arr):
        raise PineError("the array is na (empty)" if v is None else "this needs an array")
    return v.v


def _at(v, i, more=0):
    i = whole(i, "the index")
    if not -len(v) <= i < len(v) + more:
        raise PineError(f"index {i} is outside the array, which has {len(v)} item{'' if len(v) == 1 else 's'}")
    return i if i >= 0 else i + len(v)


def _grow(v):
    if len(v) > MOST_ITEMS:
        raise PineError(f"an array holds more than {MOST_ITEMS} items")


def _nums(v):
    return [q for q in (num(z) for z in v) if q is not None]


def fn(name, args, need):
    """A function that only needs its arguments' values."""
    def wrap(f):
        def h(r, x):
            return f(*r.argv(x, args, need))
        HANDLERS[name] = h
        return f
    return wrap


@handler("array.new", "array.new_float", "array.new_int", "array.new_bool", "array.new_string", "array.new_color", "array.new_line",
         "array.new_label", "array.new_box", "array.new_table", "array.new_linefill")
def _a_new(r, x):
    n, v = r.argv(x, ["size", "initial_value"])
    n = 0 if n is None else whole(n, "the size")
    if not 0 <= n <= MOST_ITEMS:
        raise PineError(f"an array can hold 0 to {MOST_ITEMS} items")
    return Arr([v] * n)


@handler("array.from")
def _a_from(r, x):
    return Arr(r.ev(a) for a in x.args[0])


@fn("array.size", ["id"], 1)
def _a_size(a):
    return len(_arr(a))


@fn("array.get", ["id", "index"], 2)
def _a_get(a, i):
    v = _arr(a)
    return v[_at(v, i)]


@fn("array.set", ["id", "index", "value"], 3)
def _a_set(a, i, q):
    v = _arr(a)
    v[_at(v, i)] = q


@fn("array.push", ["id", "value"], 2)
def _a_push(a, q):
    v = _arr(a)
    v.append(q)
    _grow(v)


@fn("array.unshift", ["id", "value"], 2)
def _a_unshift(a, q):
    v = _arr(a)
    v.insert(0, q)
    _grow(v)


@fn("array.insert", ["id", "index", "value"], 3)
def _a_insert(a, i, q):
    v = _arr(a)
    v.insert(_at(v, i, 1), q)
    _grow(v)


def _taken(a, i):
    v = _arr(a)
    if not v:
        raise PineError("the array has nothing to take out")
    return v.pop(i)


fn("array.pop", ["id"], 1)(lambda a: _taken(a, -1))
fn("array.shift", ["id"], 1)(lambda a: _taken(a, 0))
fn("array.remove", ["id", "index"], 2)(lambda a, i: _arr(a).pop(_at(a.v, i)))
fn("array.clear", ["id"], 1)(lambda a: _arr(a).clear())
fn("array.reverse", ["id"], 1)(lambda a: _arr(a).reverse())
fn("array.copy", ["id"], 1)(lambda a: Arr(_arr(a)))
fn("array.first", ["id"], 1)(lambda a: _arr(a)[_at(a.v, 0)])
fn("array.last", ["id"], 1)(lambda a: _arr(a)[_at(a.v, len(a.v) - 1)])
fn("array.includes", ["id", "value"], 2)(lambda a, q: q in _arr(a))
fn("array.indexof", ["id", "value"], 2)(lambda a, q: _arr(a).index(q) if q in a.v else -1)
fn("array.lastindexof", ["id", "value"], 2)(lambda a, q: len(a.v) - 1 - a.v[::-1].index(q) if q in _arr(a) else -1)
fn("array.every", ["id"], 1)(lambda a: all(truthy(q) for q in _arr(a)))
fn("array.some", ["id"], 1)(lambda a: any(truthy(q) for q in _arr(a)))
fn("array.abs", ["id"], 1)(lambda a: Arr(None if num(q) is None else abs(num(q)) for q in _arr(a)))


@fn("array.slice", ["id", "index_from", "index_to"], 3)
def _a_slice(a, i, j):
    v = _arr(a)
    return Arr(v[_at(v, i, 1):_at(v, j, 1)])


@fn("array.concat", ["id1", "id2"], 2)
def _a_concat(a, b):
    _arr(a).extend(list(_arr(b)))
    _grow(a.v)
    return a


@fn("array.join", ["id", "separator"], 1)
def _a_join(a, sep):
    return _short((sep or "").join(text(q) for q in _arr(a)))


@fn("array.fill", ["id", "value", "index_from", "index_to"], 2)
def _a_fill(a, q, i, j):
    v = _arr(a)
    i, j = 0 if i is None else _at(v, i, 1), len(v) if j is None else _at(v, j, 1)
    v[i:j] = [q] * max(0, j - i)


def _order(v, down):
    full = sorted((q for q in v if not isna(q)), reverse=down)
    return full + [None] * (len(v) - len(full))


@fn("array.sort", ["id", "order"], 1)
def _a_sort(a, o):
    a.v[:] = _order(_arr(a), o == "descending")


@fn("array.sort_indices", ["id", "order"], 1)
def _a_sort_indices(a, o):
    v = _arr(a)
    return Arr(sorted((i for i in range(len(v)) if not isna(v[i])), key=lambda i: v[i], reverse=o == "descending"))


def _stat(name, f, args=("id",), need=1):
    def h(a, *rest):
        v = _nums(_arr(a))
        return f(v, *rest) if v else None
    fn(f"array.{name}", list(args), need)(h)


def _nth(v, k, big):
    k = 0 if k is None else whole(k)
    v = sorted(v, reverse=big)
    return v[k] if 0 <= k < len(v) else None


def _middle(v):
    v = sorted(v)
    n = len(v) // 2
    return v[n] if len(v) % 2 else (v[n - 1] + v[n]) / 2


def _most(v):
    seen = {}
    for q in v:
        seen[q] = seen.get(q, 0) + 1
    top = max(seen.values())
    return min(q for q, c in seen.items() if c == top)


def _var(v, biased=None):
    n = len(v) - (biased is False)
    m = sum(v) / len(v)
    return sum((q - m) ** 2 for q in v) / n if n else None


def _between(v, p):
    """The value below which `p` percent lie, between two items when it falls there."""
    v, k = sorted(v), num(p) / 100 * len(v) - 0.5
    if k <= 0:
        return v[0]
    if k >= len(v) - 1:
        return v[-1]
    i = int(k)
    return v[i] + (k - i) * (v[i + 1] - v[i])


def _nearest(v, p):
    v = sorted(v)
    return v[max(0, min(len(v), math.ceil(num(p) / 100 * len(v))) - 1)]


_stat("max", lambda v, k: _nth(v, k, True), ("id", "nth"))
_stat("min", lambda v, k: _nth(v, k, False), ("id", "nth"))
_stat("sum", sum)
_stat("avg", lambda v: sum(v) / len(v))
_stat("median", _middle)
_stat("mode", _most)
_stat("range", lambda v: max(v) - min(v))
_stat("variance", _var, ("id", "biased"))
_stat("stdev", lambda v, b: None if _var(v, b) is None else math.sqrt(_var(v, b)), ("id", "biased"))
_stat("percentile_linear_interpolation", _between, ("id", "percentage"), 2)
_stat("percentile_nearest_rank", _nearest, ("id", "percentage"), 2)


@fn("array.percentrank", ["id", "index"], 2)
def _a_prank(a, i):
    v = _arr(a)
    q = v[_at(v, i)]
    return 100 * (sum(1 for z in _nums(v) if z <= q) - 1) / (len(v) - 1) if len(v) > 1 and q is not None else None


@fn("array.covariance", ["id1", "id2", "biased"], 2)
def _a_cov(a, b, biased):
    z = [(num(p), num(q)) for p, q in zip(_arr(a), _arr(b)) if num(p) is not None and num(q) is not None]
    n = len(z) - (biased is False)
    if n < 1:
        return None
    ma, mb = sum(p for p, _ in z) / len(z), sum(q for _, q in z) / len(z)
    return sum((p - ma) * (q - mb) for p, q in z) / n


@fn("array.standardize", ["id"], 1)
def _a_std(a):
    v = _nums(_arr(a))
    sd = math.sqrt(_var(v)) if v else 0
    m = sum(v) / len(v) if v else 0
    return Arr((q - m) / sd if sd else 1 for q in v)


for _n, _f in {"": None, "_leftmost": bisect.bisect_left, "_rightmost": bisect.bisect_right}.items():
    def _search(a, q, f=_f):
        v = _arr(a)
        i = bisect.bisect_left(v, q)
        there = i < len(v) and v[i] == q
        if f is None:
            return i if there else -1
        return (i if there else i - 1) if f is bisect.bisect_left else (f(v, q) - 1 if there else i)
    fn(f"array.binary_search{_n}", ["id", "val"], 2)(lambda a, q, s=_search: s(a, q))


# ---------------------------------------------------------------------------------------------------- maps
def _map(v):
    if not isinstance(v, Map):
        raise PineError("the map is na (empty)" if v is None else "this needs a map")
    return v.v


@handler("map.new")
def _m_new(r, x):
    return Map()


@fn("map.put", ["id", "key", "value"], 3)
def _m_put(m, k, v):
    d = _map(m)
    was, d[k] = d.get(k), v
    if len(d) > MOST_ITEMS:
        raise PineError(f"a map holds more than {MOST_ITEMS} items")
    return was


fn("map.get", ["id", "key"], 2)(lambda m, k: _map(m).get(k))
fn("map.contains", ["id", "key"], 2)(lambda m, k: k in _map(m))
fn("map.remove", ["id", "key"], 2)(lambda m, k: _map(m).pop(k, None))
fn("map.size", ["id"], 1)(lambda m: len(_map(m)))
fn("map.clear", ["id"], 1)(lambda m: _map(m).clear())
fn("map.keys", ["id"], 1)(lambda m: Arr(_map(m)))
fn("map.values", ["id"], 1)(lambda m: Arr(_map(m).values()))
fn("map.copy", ["id"], 1)(lambda m: Map(_map(m)))
fn("map.put_all", ["id", "id2"], 2)(lambda m, o: _map(m).update(_map(o)))


# ---------------------------------------------------------------------------------------------------- matrices
def _mat(v):
    if not isinstance(v, Mat):
        raise PineError("the matrix is na (empty)" if v is None else "this needs a matrix")
    return v


def _cell(m, i, j):
    m, i, j = _mat(m), whole(i, "the row"), whole(j, "the column")
    if not (0 <= i < len(m.v) and 0 <= j < m.wide):
        raise PineError(f"row {i}, column {j} is outside the matrix, which has {len(m.v)} rows and {m.wide} columns")
    return i, j


@fn("matrix.new", ["rows", "columns", "initial_value"], 0)
def _x_new(n, w, v):
    n, w = whole(n or 0), whole(w or 0)
    if n < 0 or w < 0 or n * w > MOST_ITEMS:
        raise PineError(f"a matrix can hold 0 to {MOST_ITEMS} items")
    return Mat([[v] * w for _ in range(n)], w)


@fn("matrix.get", ["id", "row", "column"], 3)
def _x_get(m, i, j):
    i, j = _cell(m, i, j)
    return m.v[i][j]


@fn("matrix.set", ["id", "row", "column", "value"], 4)
def _x_set(m, i, j, v):
    i, j = _cell(m, i, j)
    m.v[i][j] = v


@fn("matrix.add_row", ["id", "row", "array_id"], 1)
def _x_add_row(m, i, a):
    q = list(_arr(a)) if a is not None else [None] * _mat(m).wide
    if _mat(m).v and len(q) != m.wide:
        raise PineError(f"the new row has {len(q)} items, the matrix {m.wide} columns")
    m.v.insert(len(m.v) if i is None else whole(i), q)
    m.wide = len(q)
    _grow(m.v)


@fn("matrix.add_col", ["id", "column", "array_id"], 1)
def _x_add_col(m, j, a):
    q = list(_arr(a)) if a is not None else [None] * len(_mat(m).v)
    if not _mat(m).v:
        m.v = [[] for _ in q]
    if len(q) != len(m.v):
        raise PineError(f"the new column has {len(q)} items, the matrix {len(m.v)} rows")
    j = m.wide if j is None else whole(j)
    for row, v in zip(m.v, q):
        row.insert(j, v)
    m.wide += 1
    _grow(m.v)


@fn("matrix.remove_row", ["id", "row"], 1)
def _x_del_row(m, i):
    i, _ = _cell(m, len(_mat(m).v) - 1 if i is None else i, 0)
    return Arr(m.v.pop(i))


@fn("matrix.remove_col", ["id", "column"], 1)
def _x_del_col(m, j):
    _, j = _cell(m, 0, _mat(m).wide - 1 if j is None else j)
    m.wide -= 1
    return Arr(row.pop(j) for row in m.v)


@fn("matrix.fill", ["id", "value", "from_row", "to_row", "from_column", "to_column"], 2)
def _x_fill(m, v, a, b, c, d):
    for row in _mat(m).v[whole(a or 0):None if b is None else whole(b)]:
        for j in range(*slice(whole(c or 0), None if d is None else whole(d)).indices(m.wide)):
            row[j] = v


@fn("matrix.mult", ["id1", "id2"], 2)
def _x_mult(m, o):
    a = _mat(m).v
    if isinstance(o, (int, float)):
        return Mat([[None if q is None else q * o for q in row] for row in a], m.wide)
    b = [[q] for q in o.v] if isinstance(o, Arr) else _mat(o).v
    if m.wide != len(b):
        raise PineError("the two matrices do not fit each other for a multiplication")
    if len(a) * m.wide * (len(b[0]) if b else 0) > 2_000_000:
        raise PineError("the matrices are too large to multiply")
    out = [[None if any(p is None or q is None for p, q in zip(row, col)) else sum(p * q for p, q in zip(row, col)) for col in zip(*b)] for row in a]
    return Arr(q[0] for q in out) if isinstance(o, Arr) else Mat(out)


def _x_add(sign):
    def f(m, o):
        a = _mat(m).v
        if isinstance(o, (int, float)):
            return Mat([[None if q is None else q + sign * o for q in row] for row in a], m.wide)
        if (len(a), m.wide) != (len(_mat(o).v), o.wide):
            raise PineError("the two matrices are not the same size")
        return Mat([[None if p is None or q is None else p + sign * q for p, q in zip(u, w)] for u, w in zip(a, o.v)], m.wide)
    return f


def _solve(m, what):
    """The determinant, or the inverse (None when there is none)."""
    n = len(_mat(m).v)
    if n != m.wide or n > 60 or any(num(q) is None for row in m.v for q in row):
        raise PineError("this needs a square matrix of numbers")
    a, det = [[float(q) for q in row] + [float(i == j) for j in range(n)] for i, row in enumerate(m.v)], 1.0
    for c in range(n):
        k = max(range(c, n), key=lambda i: abs(a[i][c]))
        if abs(a[k][c]) < 1e-14:
            return 0.0 if what == "det" else None
        if k != c:
            a[c], a[k], det = a[k], a[c], -det
        det *= a[c][c]
        a[c] = [q / a[c][c] for q in a[c]]
        for i in range(n):
            if i != c and a[i][c]:
                a[i] = [p - a[i][c] * q for p, q in zip(a[i], a[c])]
    return det if what == "det" else Mat([row[n:] for row in a])


fn("matrix.sum", ["id1", "id2"], 2)(_x_add(1))
fn("matrix.diff", ["id1", "id2"], 2)(_x_add(-1))
fn("matrix.det", ["id"], 1)(lambda m: _solve(m, "det"))
fn("matrix.inv", ["id"], 1)(lambda m: _solve(m, "inv"))
fn("matrix.rows", ["id"], 1)(lambda m: len(_mat(m).v))
fn("matrix.columns", ["id"], 1)(lambda m: _mat(m).wide)
fn("matrix.elements_count", ["id"], 1)(lambda m: len(_mat(m).v) * m.wide)
fn("matrix.is_square", ["id"], 1)(lambda m: len(_mat(m).v) == m.wide)
fn("matrix.row", ["id", "row"], 2)(lambda m, i: Arr(m.v[_cell(m, i, 0)[0]]))
fn("matrix.col", ["id", "column"], 2)(lambda m, j: Arr(row[_cell(m, 0, j)[1]] for row in _mat(m).v))
fn("matrix.copy", ["id"], 1)(lambda m: Mat(_mat(m).v, m.wide))
fn("matrix.transpose", ["id"], 1)(lambda m: Mat(zip(*_mat(m).v), len(m.v)))
fn("matrix.trace", ["id"], 1)(lambda m: sum(num(_mat(m).v[i][i]) or 0 for i in range(min(len(m.v), m.wide))))
fn("matrix.submatrix", ["id", "from_row", "to_row", "from_column", "to_column"], 1)(
    lambda m, a, b, c, d: Mat([row[whole(c or 0):None if d is None else whole(d)] for row in _mat(m).v[whole(a or 0):None if b is None else whole(b)]]))
for _n, _f in {"max": max, "min": min, "avg": lambda v: sum(v) / len(v), "median": _middle, "mode": _most}.items():
    fn(f"matrix.{_n}", ["id"], 1)(lambda m, f=_f: (lambda v: f(v) if v else None)(_nums(q for row in _mat(m).v for q in row)))


@fn("matrix.swap_rows", ["id", "row1", "row2"], 3)
def _x_swap(m, a, b):
    a, b = _cell(m, a, 0)[0], _cell(m, b, 0)[0]
    m.v[a], m.v[b] = m.v[b], m.v[a]


@fn("matrix.sort", ["id", "column", "order"], 1)
def _x_sort(m, j, o):
    j = _cell(m, 0, j or 0)[1]
    m.v.sort(key=lambda row: (num(row[j]) is None, num(row[j]) or 0), reverse=o == "descending")


# ---------------------------------------------------------------------------------------------------- drawings
CONST.update({f"{a}.style_{b}": b for a in ("line", "hline") for b in ("solid", "dashed", "dotted", "arrow_left", "arrow_right", "arrow_both") if a == "line" or b in ("solid", "dashed", "dotted")})
CONST.update({f"label.style_{q}": q for q in ("none", "xcross", "cross", "triangleup", "triangledown", "flag", "circle", "arrowup", "arrowdown", "label_up",
                                              "label_down", "label_left", "label_right", "label_lower_left", "label_lower_right", "label_upper_left",
                                              "label_upper_right", "label_center", "square", "diamond", "text_outline")})
CONST.update({f"extend.{q}": q for q in ("none", "left", "right", "both")})
CONST.update({f"position.{a}_{b}": f"{a}_{b}" for a in ("top", "middle", "bottom") for b in ("left", "center", "right")})
CONST.update({f"text.align_{q}": q for q in ("left", "center", "right", "top", "bottom")})
CONST.update({"xloc.bar_index": "bar_index", "xloc.bar_time": "bar_time", "yloc.price": "price", "yloc.abovebar": "above", "yloc.belowbar": "below",
              "text.wrap_auto": "auto", "text.wrap_none": "none", "text.format_none": "", "text.format_bold": "bold", "text.format_italic": "italic",
              "font.family_default": "default", "font.family_monospace": "monospace", "order.ascending": "ascending", "order.descending": "descending",
              "barmerge.gaps_off": False, "barmerge.gaps_on": True, "barmerge.lookahead_off": False, "barmerge.lookahead_on": True,
              "format.mintick": "mintick", "format.inherit": "inherit", "scale.right": "right", "scale.left": "left", "scale.none": "none",
              "alert.freq_all": "all", "alert.freq_once_per_bar": "bar", "alert.freq_once_per_bar_close": "close", "display.pane": "all",
              "display.data_window": "none", "display.price_scale": "none", "display.status_line": "none", "currency.INR": "INR", "currency.USD": "USD",
              "currency.NONE": "", "plot.linestyle_solid": "solid", "plot.linestyle_dashed": "dashed", "plot.linestyle_dotted": "dotted",
              "plot.style_steplinebr": "stepline", "plot.style_stepline_diamond": "stepline", "math.phi": (1 + math.sqrt(5)) / 2,
              "math.rphi": (math.sqrt(5) - 1) / 2, "session.regular": "regular", "session.extended": "extended", "adjustment.none": "none",
              "adjustment.splits": "splits", "adjustment.dividends": "dividends", "syminfo.prefix": "NSE", "syminfo.currency": "INR",
              "syminfo.type": "stock", "syminfo.timezone": "Asia/Kolkata", "syminfo.session": "regular", "syminfo.pointvalue": 1, "syminfo.minmove": 5,
              "syminfo.pricescale": 100, "syminfo.country": "IN", "syminfo.volumetype": "base", "chart.is_standard": True, "chart.is_heikinashi": False,
              "chart.is_renko": False, "timeframe.isseconds": False, "timeframe.isticks": False,
              **{f"dayofweek.{q}": i for i, q in enumerate(("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"), 1)}})

DRAWS = ("line.new", "label.new", "box.new", "table.new", "polyline.new")
PLURAL = ("line", "label", "box", "polyline")
BLUE, WHITE = Color.parse(P.NAMED["blue"]), Color.parse("#FFFFFF")


def most(*counts):
    return {k: max(1, min(100 if k == "polyline" else 500, int(num(c)))) for k, c in zip(PLURAL, counts) if num(c) is not None}


def _add(r, d):
    there = r.draw.setdefault(d.kind, [])
    there.append(d)
    if len(there) > r.most.get(d.kind, 50 if d.kind in PLURAL else 500):
        there.pop(0)
    return d


def _pt(p):
    if not isinstance(p, Point):
        raise PineError("this needs a chart.point")
    return p


def _put(d, x, y, p, xloc):
    """A chart.point into an x and a y."""
    d[x], d[y] = (p.f["time"] if xloc == "bar_time" else p.f["index"]) if p else None, p.f["price"] if p else None


def _points(r, x, plain, with_points, ends):
    """The arguments of a drawing given by its coordinates or by chart.points."""
    pos, kw = x.args
    by_point = with_points[0] in kw or (pos and isinstance(r.quiet(pos[0]), Point))
    a = bind(r, x, with_points if by_point else plain)
    if by_point:
        for name, (h, v) in ends.items():
            p = a.pop(name, None)
            _put(a, h, v, _pt(p) if p is not None else None, a.get("xloc"))
    return a


L_ARGS = ["xloc", "extend", "color", "style", "width", "force_overlay"]


@handler("line.new")
def _l_new(r, x):
    a = _points(r, x, ["x1", "y1", "x2", "y2"] + L_ARGS, ["first_point", "second_point"] + L_ARGS, {"first_point": ("x1", "y1"), "second_point": ("x2", "y2")})
    return _add(r, Draw("line", **{"xloc": "bar_index", "extend": "none", "color": BLUE, "style": "solid", "width": 1, **a}))


B_ARGS = ["yloc", "color", "style", "textcolor", "size", "textalign", "tooltip", "text_font_family", "force_overlay", "text_formatting"]


@handler("label.new")
def _b_new(r, x):
    a = _points(r, x, ["x", "y", "text", "xloc"] + B_ARGS, ["point", "text", "xloc"] + B_ARGS, {"point": ("x", "y")})
    return _add(r, Draw("label", **{"text": "", "xloc": "bar_index", "yloc": "price", "color": BLUE, "style": "label_down", "textcolor": WHITE, "size": "normal",
                                    "textalign": "center", "tooltip": None, **a}))


X_ARGS = ["border_color", "border_width", "border_style", "extend", "xloc", "bgcolor", "text", "text_size", "text_color", "text_halign", "text_valign",
          "text_wrap", "text_font_family", "force_overlay", "text_formatting"]


@handler("box.new")
def _x_box(r, x):
    a = _points(r, x, ["left", "top", "right", "bottom"] + X_ARGS, ["top_left", "bottom_right"] + X_ARGS, {"top_left": ("left", "top"), "bottom_right": ("right", "bottom")})
    return _add(r, Draw("box", **{"border_color": BLUE, "border_width": 1, "border_style": "solid", "extend": "none", "xloc": "bar_index", "bgcolor": BLUE,
                                  "text": "", "text_size": "auto", "text_color": Color(0, 0, 0), "text_halign": "center", "text_valign": "center", **a}))


@handler("linefill.new")
def _f_new(r, x):
    a = bind(r, x, ["line1", "line2", "color"])
    if a.get("line1") is None or a.get("line2") is None:
        return None
    r.draw["linefill"] = [f for f in r.draw.get("linefill", []) if (f.f["line1"], f.f["line2"]) != (a["line1"], a["line2"])]      # one between two lines, as in Pine
    return _add(r, Draw("linefill", **{"color": None, **a}))


@handler("polyline.new")
def _p_new(r, x):
    a = bind(r, x, ["points", "curved", "closed", "xloc", "line_color", "fill_color", "line_style", "line_width", "force_overlay"])
    pts = [Point(**_pt(p).f) for p in _arr(a.get("points"))][:10_000]
    return _add(r, Draw("polyline", **{"curved": False, "closed": False, "xloc": "bar_index", "line_color": BLUE, "fill_color": None, "line_style": "solid",
                                       "line_width": 1, **a, "points": pts}))


@handler("table.new")
def _t_new(r, x):
    a = bind(r, x, ["position", "columns", "rows", "bgcolor", "frame_color", "frame_width", "border_color", "border_width", "force_overlay"])
    n = whole(a.get("columns") or 1) * whole(a.get("rows") or 1)
    if n > 10_000:
        raise PineError("a table can have at most 10000 cells")
    return _add(r, Draw("table", **{"bgcolor": None, "frame_color": None, "frame_width": 0, "border_color": None, "border_width": 0, **a, "cells": {}, "merged": []}))


C_ARGS = ["text", "width", "height", "text_color", "text_halign", "text_valign", "text_size", "bgcolor", "tooltip", "text_font_family", "text_formatting"]


def _where(t, c, w):
    c, w = whole(c, "the column"), whole(w, "the row")
    if not (0 <= c < whole(t.f.get("columns") or 1) and 0 <= w < whole(t.f.get("rows") or 1)):
        raise PineError(f"column {c}, row {w} is outside the table")
    return c, w


@handler("table.cell")
def _t_cell(r, x):
    a = bind(r, x, ["table_id", "column", "row"] + C_ARGS)
    t = a.pop("table_id", None)
    if t is not None:
        at = _where(t, a.pop("column", None), a.pop("row", None))
        t.f["cells"][at] = {"text": "", "text_color": Color(0, 0, 0), "text_halign": "center", "text_valign": "center", "text_size": "normal", "bgcolor": None, **a}


@handler("table.merge_cells")
def _t_merge(r, x):
    t, *q = r.argv(x, ["table_id", "start_column", "start_row", "end_column", "end_row"], 5)
    if t is not None:
        t.f["merged"].append((*_where(t, q[0], q[1]), *_where(t, q[2], q[3])))


@handler("table.clear")
def _t_clear(r, x):
    t, a, b, c, d = r.argv(x, ["table_id", "start_column", "start_row", "end_column", "end_row"], 3)
    if t is not None:
        a, b = whole(a), whole(b)
        c, d = whole(t.f.get("columns") or 1) - 1 if c is None else whole(c), whole(t.f.get("rows") or 1) - 1 if d is None else whole(d)
        t.f["cells"] = {(i, j): v for (i, j), v in t.f["cells"].items() if not (a <= i <= c and b <= j <= d)}


for _q in C_ARGS:
    def _cell_set(r, x, q=_q):
        t, c, w, v = r.argv(x, ["table_id", "column", "row", q], 3)
        if t is not None and (whole(c), whole(w)) in t.f["cells"]:
            t.f["cells"][(whole(c), whole(w))][q] = v
    HANDLERS[f"table.cell_set_{_q}"] = _cell_set


def _setter(kind_, name, names):
    """line.set_xy1(id, x, y) and the like. A drawing that is na is passed over, as in Pine."""
    def h(r, x):
        d, *v = r.argv(x, ["id"] + names, 1)
        if d is None:
            return
        if not isinstance(d, Draw) or d.kind != kind_:
            raise PineError(f"{kind_}.{name}() needs a {kind_}")
        d.f.update(zip(names, v))
    HANDLERS[f"{kind_}.{name}"] = h


SETS = {"line": {"set_x1": ["x1"], "set_y1": ["y1"], "set_x2": ["x2"], "set_y2": ["y2"], "set_xy1": ["x1", "y1"], "set_xy2": ["x2", "y2"], "set_color": ["color"],
                 "set_style": ["style"], "set_width": ["width"], "set_extend": ["extend"], "set_xloc": ["x1", "x2", "xloc"]},
        "label": {"set_x": ["x"], "set_y": ["y"], "set_xy": ["x", "y"], "set_text": ["text"], "set_color": ["color"], "set_textcolor": ["textcolor"],
                  "set_style": ["style"], "set_size": ["size"], "set_textalign": ["textalign"], "set_tooltip": ["tooltip"], "set_yloc": ["yloc"],
                  "set_xloc": ["x", "xloc"], "set_text_font_family": ["text_font_family"], "set_text_formatting": ["text_formatting"]},
        "box": {"set_left": ["left"], "set_top": ["top"], "set_right": ["right"], "set_bottom": ["bottom"], "set_lefttop": ["left", "top"],
                "set_rightbottom": ["right", "bottom"], "set_border_color": ["border_color"], "set_border_width": ["border_width"],
                "set_border_style": ["border_style"], "set_extend": ["extend"], "set_bgcolor": ["bgcolor"], "set_text": ["text"], "set_text_size": ["text_size"],
                "set_text_color": ["text_color"], "set_text_halign": ["text_halign"], "set_text_valign": ["text_valign"], "set_text_wrap": ["text_wrap"],
                "set_text_font_family": ["text_font_family"], "set_text_formatting": ["text_formatting"], "set_xloc": ["left", "right", "xloc"]},
        "linefill": {"set_color": ["color"]},
        "table": {"set_position": ["position"], "set_bgcolor": ["bgcolor"], "set_frame_color": ["frame_color"], "set_frame_width": ["frame_width"],
                  "set_border_color": ["border_color"], "set_border_width": ["border_width"]}}
GETS = {"line": {"get_x1": "x1", "get_y1": "y1", "get_x2": "x2", "get_y2": "y2"}, "label": {"get_x": "x", "get_y": "y", "get_text": "text"},
        "box": {"get_left": "left", "get_top": "top", "get_right": "right", "get_bottom": "bottom"}, "linefill": {"get_line1": "line1", "get_line2": "line2"}}
for _k, _d in SETS.items():
    for _q, _a in _d.items():
        _setter(_k, _q, _a)
for _k, _d in GETS.items():
    for _q, _a in _d.items():
        fn(f"{_k}.{_q}", ["id"], 1)(lambda d, a=_a: None if d is None else d.f.get(a))
for _k, _q, _h, _v in (("line", "set_first_point", "x1", "y1"), ("line", "set_second_point", "x2", "y2"), ("label", "set_point", "x", "y"),
                       ("box", "set_top_left_point", "left", "top"), ("box", "set_bottom_right_point", "right", "bottom")):
    fn(f"{_k}.{_q}", ["id", "point"], 2)(lambda d, p, h=_h, v=_v: None if d is None else _put(d.f, h, v, p, d.f["xloc"]))
for _k in ("line", "label", "box", "linefill", "polyline", "table"):
    def _delete(r, x, k=_k):
        d = r.argv(x, ["id"], 1)[0]
        there = r.draw.get(k, [])
        if d is not None and d in there:
            there.remove(d)
    HANDLERS[f"{_k}.delete"] = _delete
for _k in ("line", "label", "box"):
    def _copy(r, x):
        d = r.argv(x, ["id"], 1)[0]
        return None if d is None else _add(r, Draw(d.kind, **d.f))
    HANDLERS[f"{_k}.copy"] = _copy


@fn("line.get_price", ["id", "x"], 2)
def _l_price(d, at):
    if d is None:
        return None
    x1, y1, x2, y2, at = (num(q) for q in (d.f["x1"], d.f["y1"], d.f["x2"], d.f["y2"], at))
    if None in (x1, y1, x2, y2, at) or x1 == x2:
        return None
    return y1 + (y2 - y1) * (at - x1) / (x2 - x1)


@fn("chart.point.new", ["time", "index", "price"], 3)
def _cp_new(t, i, p):
    return Point(time=t, index=i, price=p)


fn("chart.point.from_index", ["index", "price"], 2)(lambda i, p: Point(time=None, index=i, price=p))
fn("chart.point.from_time", ["time", "price"], 2)(lambda t, p: Point(time=t, index=None, price=p))
fn("chart.point.copy", ["id"], 1)(lambda p: None if p is None else Point(**p.f))


@handler("chart.point.now")
def _cp_now(r, x):
    p = r.argv(x, ["price"])[0]
    return Point(time=r.b["time"][r.i] * 1000, index=r.i, price=r.b["close"][r.i] if p is None else p)


@handler("fill")
def _fill(r, x):
    pos, kw = x.args
    shaded = "top_color" in kw or "top_value" in kw or len(pos) >= 6
    a = bind(r, x, ["plot1", "plot2", "top_value", "bottom_value", "top_color", "bottom_color", "title", "display", "fillgaps", "editable"] if shaded else
             ["plot1", "plot2", "color", "title", "editable", "show_last", "fillgaps", "display"])
    p, q = a.get("plot1", a.get("hline1")), a.get("plot2", a.get("hline2"))
    if not isinstance(p, Ref) or not isinstance(q, Ref):
        raise PineError("fill() goes between two plot() or two hline() lines: a = plot(...)")
    c = a.get("color")
    if shaded:
        c = a.get("top_color") or a.get("bottom_color")
        r.warn("A fill that fades from one colour to another is drawn in one colour")
    f = r.fills.setdefault(x.id, {"a": p.id, "b": q.id, "colors": [None] * r.n})
    f["colors"][r.i] = c.css() if isinstance(c, Color) else None


def fills(r):
    """[{"a", "b": the numbers of two plots ("p1") or levels ("h0"), "colors"}]"""
    name = {**{k: r.plots[k]["id"] for k in r.order}, **{k: f"h{i}" for i, k in enumerate(r.hlines)}}
    return [{**f, "a": name[f["a"]], "b": name[f["b"]]} for f in r.fills.values() if f["a"] in name and f["b"] in name and any(f["colors"])]


def _bar_of(r, t):
    """Where a time (milliseconds) is on the chart, in candles; past the last one, by the usual space between two."""
    t = num(t)
    if t is None:
        return None
    ts, t = r.b["time"], t / 1000
    if t > ts[-1]:
        gaps = sorted(b - a for a, b in zip(ts[-30:], ts[-29:]))
        return r.n - 1 + (t - ts[-1]) / (gaps[len(gaps) // 2] if gaps else 86400)
    return max(0, bisect.bisect_right(ts, t) - 1)


def _css(c):
    return c.css() if isinstance(c, Color) and c.a > 0 else None


def drawings(r):
    """What is on the chart after the last candle, as plain values: {"lines", "labels", "boxes", "fills", "polylines", "tables"}."""
    def at(d, x):
        v = _bar_of(r, d.f.get(x)) if d.f.get("xloc") == "bar_time" else num(d.f.get(x))
        return v if v is not None and abs(v) < 1e7 else None

    def price(v):
        v = num(v)
        return round(float(v), 6) if v is not None and math.isfinite(v) else None

    def width(v, least=1):
        return max(least, min(20, int(num(v) or 0)))
    out = {"lines": [], "labels": [], "boxes": [], "fills": [], "polylines": [], "tables": []}

    def ends(d):
        q = [at(d, "x1"), price(d.f.get("y1")), at(d, "x2"), price(d.f.get("y2"))]
        return None if None in q else {"x1": q[0], "y1": q[1], "x2": q[2], "y2": q[3], "extend": d.f["extend"] or "none"}
    for d in r.draw.get("line", []):
        q = ends(d)
        if q and _css(d.f["color"]):
            out["lines"].append({**q, "color": _css(d.f["color"]), "style": d.f["style"] or "solid", "width": width(d.f["width"])})
    alive = set(map(id, r.draw.get("line", [])))
    for d in r.draw.get("linefill", []):
        a, b = d.f["line1"], d.f["line2"]
        if id(a) in alive and id(b) in alive and _css(d.f["color"]) and ends(a) and ends(b):
            out["fills"].append({"a": ends(a), "b": ends(b), "color": _css(d.f["color"])})
    for d in r.draw.get("box", []):
        q = [at(d, "left"), price(d.f.get("top")), at(d, "right"), price(d.f.get("bottom"))]
        if None not in q:
            out["boxes"].append({"x1": q[0], "y1": q[1], "x2": q[2], "y2": q[3], "extend": d.f["extend"] or "none", "bg": _css(d.f["bgcolor"]), "color": _css(d.f["border_color"]),
                                 "width": width(d.f["border_width"], 0), "style": d.f["border_style"] or "solid", **_words(d.f, "text_color")})
    for d in r.draw.get("label", []):
        i, y, side = at(d, "x"), price(d.f.get("y")), d.f["yloc"]
        if i is not None and side in ("above", "below"):
            y = r.b["high" if side == "above" else "low"][int(i)] if 0 <= i < r.n else None
        if i is not None and y is not None:
            out["labels"].append({"x": i, "y": y, "side": side, "color": _css(d.f["color"]), "style": d.f["style"] or "none", "align": d.f["textalign"] or "center",
                                  **_words({**d.f, "text_size": d.f["size"]}, "textcolor")})
    for d in r.draw.get("polyline", []):
        time = d.f["xloc"] == "bar_time"
        pts = [(_bar_of(r, p.f["time"]) if time else num(p.f["index"]), price(p.f["price"])) for p in d.f["points"]]
        pts = [q for q in pts if None not in q]
        if len(pts) > 1:
            out["polylines"].append({"points": pts, "curved": truthy(d.f["curved"]), "closed": truthy(d.f["closed"]), "color": _css(d.f["line_color"]),
                                     "bg": _css(d.f["fill_color"]), "style": d.f["line_style"] or "solid", "width": width(d.f["line_width"])})
    last = {d.f.get("position"): d for d in r.draw.get("table", []) if d.f["cells"]}          # one in each place: the newest
    for place, d in last.items():
        out["tables"].append({"position": place or "top_right", "bg": _css(d.f["bgcolor"]), "frame": _css(d.f["frame_color"]), "frame_width": width(d.f["frame_width"], 0),
                              "border": _css(d.f["border_color"]), "border_width": width(d.f["border_width"], 0), "merged": d.f["merged"][:200],
                              "cells": [{"c": c, "r": w, "bg": _css(q["bgcolor"]), "w": num(q.get("width")) or 0, "h": num(q.get("height")) or 0, **_words(q, "text_color")}
                                        for (c, w), q in d.f["cells"].items()]})
    return {k: v for k, v in out.items() if v}


SIZES = {"tiny": 8, "small": 10, "normal": 12, "auto": 12, "large": 16, "huge": 24}
CONST["size.auto"] = "auto"


def _words(f, color):
    s = f.get("text_size")
    s = SIZES.get(s, 12) if isinstance(s, str) or num(s) is None else max(6, min(60, int(num(s)))) or 12
    t = f.get("text")
    return {"text": "" if t is None else str(t)[:P.MAX_TEXT], "text_color": _css(f.get(color)), "size": s, "halign": f.get("text_halign") or "center",
            "valign": f.get("text_valign") or "center", "bold": "bold" in str(f.get("text_formatting") or "")}


# ---------------------------------------------------------------------------------------------------- text
def _short(s):
    if len(s) > P.MAX_TEXT:
        raise PineError(f"a text is longer than {P.MAX_TEXT} characters")
    return s


def text(v, f=None):
    """str.tostring()"""
    if isna(v):
        return "NaN"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, EnumItem):
        return v.title
    if isinstance(v, Arr):
        return _short("[" + ", ".join(text(q, f) for q in v.v) + "]")
    if isinstance(v, Mat):
        return _short("\n".join("[" + ", ".join(text(q, f) for q in row) + "]" for row in v.v))
    if not isinstance(v, (int, float)):
        return str(v)
    if f in ("mintick", "price"):
        return f"{math.floor(v / 0.05 + 0.5) * 0.05:.2f}"
    if f == "percent":
        return f"{v:.2f}%"
    if f == "volume":
        a = abs(v)
        return next((f"{v / k:.3f}".rstrip("0").rstrip(".") + s for k, s in ((1e9, "B"), (1e6, "M"), (1e3, "K")) if a >= k), number(v, "#.###"))
    return number(v, f if isinstance(f, str) and re.search("[#0]", f) else "#.##########")


def number(v, f):
    """A number in a pattern of # and 0, as in Pine: "#.##", "0.00", "#,###.0", "#.#%"."""
    if isinstance(v, float) and not math.isfinite(v):
        return "∞" if v > 0 else "-∞"
    m = re.search(r"[#0,]*(?:\.[#0]*)?", f[re.search("[#0]", f).start():])
    at = re.search("[#0]", f).start()
    core, before, after = m.group(0), f[:at], f[at + len(m.group(0)):]
    a, _, b = core.partition(".")
    if "%" in after:
        v = v * 100
    s = f"{abs(v):.{min(len(b), 16)}f}"
    w, _, d = s.partition(".")
    while d and len(d) > b.count("0") and d[-1] == "0":
        d = d[:-1]
    w = w.zfill(a.count("0"))
    if "," in a:
        n = len(a) - a.rindex(",") - 1 or 3
        w = re.sub(rf"(?<=\d)(?=(?:\d{{{n}}})+$)", ",", w)
    sign = "-" if v < 0 and (w.strip("0,") or d.strip("0")) else ""
    return f"{before}{sign}{w}{'.' + d if d else ''}{after}"


def _s(v):
    return "" if v is None else text(v) if not isinstance(v, str) else v


fn("str.length", ["string"], 1)(lambda s: len(_s(s)))
fn("str.contains", ["source", "str"], 2)(lambda s, q: _s(q) in _s(s))
fn("str.startswith", ["source", "str"], 2)(lambda s, q: _s(s).startswith(_s(q)))
fn("str.endswith", ["source", "str"], 2)(lambda s, q: _s(s).endswith(_s(q)))
fn("str.upper", ["source"], 1)(lambda s: _s(s).upper())
fn("str.lower", ["source"], 1)(lambda s: _s(s).lower())
fn("str.trim", ["source"], 1)(lambda s: _s(s).strip())
fn("str.pos", ["source", "str"], 2)(lambda s, q: (lambda k: None if k < 0 else k)(_s(s).find(_s(q))))
fn("str.split", ["string", "separator"], 2)(lambda s, q: Arr(_s(s).split(q) if q else list(_s(s))))
fn("str.replace_all", ["source", "target", "replacement"], 3)(lambda s, a, b: _short(_s(s).replace(_s(a), _s(b)) if len(_s(s)) * max(1, len(_s(b))) < 1e7 else _s(s) + " " * P.MAX_TEXT))
fn("str.substring", ["source", "begin_pos", "end_pos"], 2)(lambda s, a, b: _s(s)[max(0, whole(a)):None if b is None else max(0, whole(b))])
fn("str.repeat", ["source", "repeat", "separator"], 2)(lambda s, n, q: _short(_s(q).join([_s(s)] * max(0, min(P.MAX_TEXT + 1, whole(n))))))


@fn("str.replace", ["source", "target", "replacement", "occurrence"], 3)
def _s_replace(s, a, b, k):
    parts, k = _s(s).split(_s(a)) if a else [_s(s)], whole(k or 0)
    if not 0 <= k < len(parts) - 1:
        return _s(s)
    return _short(_s(a).join(parts[:k + 1]) + _s(b) + _s(a).join(parts[k + 1:]))


@fn("str.tonumber", ["string"], 1)
def _s_num(s):
    try:
        v = float(_s(s))
        return v if math.isfinite(v) else None
    except ValueError:
        return None


@handler("str.format")
def _s_format(r, x):
    f, *a = (r.ev(q) for q in x.args[0])

    def one(m):
        if m.group(0)[0] == "'":
            return m.group(0)[1:-1] or "'"
        k, how, pat = int(m.group(1)), m.group(2), m.group(3)
        if k >= len(a):
            return m.group(0)
        v = a[k]
        if how in ("date", "time") and num(v) is not None:
            return stamp(num(v), pat or ("yyyy-MM-dd" if how == "date" else "HH:mm:ss"), None)
        if how == "number" and num(v) is not None:
            return {"percent": lambda: number(v, "#%"), "integer": lambda: number(v, "#"), "currency": lambda: "₹" + number(v, "#,###.00")}.get(pat, lambda: text(v, pat or "#,###.###"))()
        return number(v, "#,###.###") if isinstance(v, float) else text(v)
    return _short(re.sub(r"'[^']*'|\{(\d+)(?:,\s*(number|date|time)(?:,\s*([^}]*))?)?\}", one, _s(f)))


TZ_CHOICES = ["Indian market time", "Automatic", "As written"]          # the first is the default: every zone a script names is read as India's
INDIAN = contextvars.ContextVar("pine_indian_time", default=False)        # every named zone is read as India's
FOREIGN = re.compile(r"""["'](?:(?:America|Europe|Australia|Pacific|Africa|US|Atlantic)/[A-Za-z_/]+|Asia/(?!Kolkata|Calcutta)[A-Za-z_]+|UTC[+-]?[0-9:]*|GMT(?![+]0?5:?30)[+-]?[0-9:]*)["']""")


# (zones, candle times in ms): zones read as India's because the script's sessions in them never meet NSE hours. Only the clock of a
# candle (hour(time, zone)) and the timestamps the script builds in that zone are moved: an instant converted to that zone is not.
SWAP = contextvars.ContextVar("pine_swapped_zones", default=(frozenset(), frozenset()))
TIME_CALL = re.compile(r"""\btime(?:_close)?\s*\([^()]*?,\s*(["'])([^"']*)\1\s*,\s*(["'])([^"']+)\3""")


def named_zones(src):
    """Every zone outside India that the script writes out, as text."""
    return frozenset(m.strip("\"'") for m in FOREIGN.findall(src))


def auto_swap(src, times):
    """The foreign zones a script names in time(..., "session", "zone") whose session never falls in NSE hours on any of these
    candles' days. The script means its market's hours, so that zone (in hour(), dayofweek() and the rest too) is read as India's."""
    if not times:
        return frozenset()
    days = {times[0], times[len(times) // 2], times[-1]}
    out = set()
    for m in TIME_CALL.finditer(src):
        session, zone = m.group(2), m.group(4)
        if session in ("regular", "extended", "") or not FOREIGN.search(f'"{zone}"'):
            continue
        try:
            if _zone(zone) != ZONE and all(_never_in_market_hours(t, session, zone) for t in days):
                out.add(zone)
        except PineError:
            pass
    return frozenset(out)


def _never_in_market_hours(t, session, zone):
    """Is there no minute of NSE's day (09:15 to 15:30) inside the session, read in that zone, on the date of `t`?"""
    day = (int(t) + IST) // 86400 * 86400 - IST
    return not any(_in_session(day + m * 60, session, zone) for m in range(555, 930, 5))


def _zone(z):
    """A time zone by TradingView's names: "Asia/Kolkata", "America/New_York", "GMT+5:30", "UTC". India's when none is named."""
    if isinstance(z, datetime.tzinfo):
        return z
    if not z or z in ("exchange", "IST", "syminfo.timezone") or INDIAN.get():
        return ZONE
    z = str(z).strip()
    m = re.fullmatch(r"(?:GMT|UTC)(?:([+-])(\d{1,2})(?::?(\d\d))?)?", z)
    if m:
        mins = (int(m[2]) * 60 + int(m[3] or 0)) * (-1 if m[1] == "-" else 1) if m[1] else 0
        return datetime.timezone(datetime.timedelta(minutes=mins))
    try:
        return zoneinfo.ZoneInfo(z)
    except (ValueError, KeyError, OSError, zoneinfo.ZoneInfoNotFoundError):
        raise PineError(f'"{z}" is not a time zone: use a name like "Asia/Kolkata" or "America/New_York", or "GMT+5:30"') from None


def _when(ms, z=None):
    """The clock's reading in a time zone at a moment (milliseconds)."""
    utc = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(milliseconds=float(ms))
    zones, bars = SWAP.get()
    return utc.astimezone(ZONE if z in zones and int(round(float(ms))) in bars else _zone(z))


def stamp(ms, f, z):
    d = _when(ms, z)
    off = int(d.utcoffset().total_seconds() // 60)
    parts = {"yyyy": f"{d.year:04}", "yy": f"{d.year % 100:02}", "y": f"{d.year}", "MMMM": f"{d:%B}", "MMM": f"{d:%b}", "MM": f"{d.month:02}", "M": f"{d.month}", "dd": f"{d.day:02}",
             "d": f"{d.day}", "EEEE": f"{d:%A}", "EEE": f"{d:%a}", "E": f"{d:%a}", "HH": f"{d.hour:02}", "H": f"{d.hour}", "hh": f"{(d.hour + 11) % 12 + 1:02}",
             "h": f"{(d.hour + 11) % 12 + 1}", "mm": f"{d.minute:02}", "m": f"{d.minute}", "ss": f"{d.second:02}", "s": f"{d.second}", "a": f"{d:%p}",
             "Z": f"{'-' if off < 0 else '+'}{abs(off) // 60:02}{abs(off) % 60:02}"}
    return re.sub(r"'([^']*)'|([A-Za-z])\2*", lambda m: m.group(1) if m.group(1) is not None else parts.get(m.group(0), m.group(0)), f)


@fn("str.format_time", ["time", "format", "timezone"], 1)
def _s_time(t, f, z):
    return "NaN" if num(t) is None else stamp(num(t), f or "yyyy-MM-dd'T'HH:mm:ssZ", z)


# ---------------------------------------------------------------------------------------------------- numbers, colours, casts
fn("int", ["x"], 1)(lambda v: None if num(v) is None or not math.isfinite(num(v)) else int(num(v)))
fn("float", ["x"], 1)(lambda v: None if num(v) is None else float(num(v)))
fn("bool", ["x"], 1)(lambda v: truthy(v))
fn("string", ["x"], 1)(lambda v: None if v is None else _s(v))
for _k in ("color", "line", "label", "box", "table", "linefill"):
    fn(_k, ["x"], 1)(lambda v: v)
fn("math.round_to_mintick", ["number"], 1)(lambda v: None if num(v) is None else round(math.floor(num(v) / 0.05 + 0.5) * 0.05, 2))
for _n, _f in {"math.asin": math.asin, "math.acos": math.acos}.items():
    HANDLERS[_n] = P._m1(_f)
fn("color.r", ["color"], 1)(lambda c: None if c is None else c.r)
fn("color.g", ["color"], 1)(lambda c: None if c is None else c.g)
fn("color.b", ["color"], 1)(lambda c: None if c is None else c.b)
fn("color.t", ["color"], 1)(lambda c: None if c is None else round((1 - c.a) * 100, 4))


@fn("color.from_gradient", ["value", "bottom_value", "top_value", "bottom_color", "top_color"], 5)
def _gradient(v, lo, hi, a, b):
    v, lo, hi = num(v), num(lo), num(hi)
    if None in (v, lo, hi) or not isinstance(a, Color) or not isinstance(b, Color):
        return None
    k = max(0.0, min(1.0, (v - lo) / (hi - lo))) if hi != lo else 1.0
    return Color(*(round(p + (q - p) * k) for p, q in ((a.r, b.r), (a.g, b.g), (a.b, b.b))), a.a + (b.a - a.a) * k)


@handler("math.random")
def _random(r, x):
    raise PineError("math.random() is not supported: the chart would change every time it is drawn")


@handler("runtime.error")
def _error(r, x):
    if r.rec is None:
        raise PineError(f"the script stopped itself: {_s(r.argv(x, ['message'], 1)[0])}")


# ---------------------------------------------------------------------------------------------------- more ta.*
def _window(name, f, args, n_at=1):
    @handler(name)
    def h(r, x):
        a = r.argv(x, args, n_at + 1)
        s = r.series(x)
        s.push(num(a[0]))
        w = s.window(P._len(a[n_at]))
        return f(w, *a[n_at + 1:]) if w else None


_window("ta.median", lambda w: _middle(w), ["source", "length"])
_window("ta.mode", lambda w: _most(w), ["source", "length"])
_window("ta.range", lambda w: max(w) - min(w), ["source", "length"])
_window("ta.percentile_linear_interpolation", lambda w, p: _between(w, p), ["source", "length", "percentage"])
_window("ta.percentile_nearest_rank", lambda w, p: _nearest(w, p), ["source", "length", "percentage"])


@handler("ta.percentrank")
def _prank(r, x):
    src, n = r.argv(x, ["source", "length"], 2)
    s, n = r.series(x), P._len(n)
    s.push(num(src))
    w = s.window(n + 1)
    return 100 * sum(1 for q in w[:-1] if q <= w[-1]) / n if w else None


@handler("ta.swma")
def _swma(r, x):
    s = r.series(x)
    s.push(num(r.argv(x, ["source"], 1)[0]))
    w = s.window(4)
    return (w[0] + 2 * w[1] + 2 * w[2] + w[3]) / 6 if w else None


@handler("ta.alma")
def _alma(r, x):
    src, n, off, sig, fl = r.argv(x, ["series", "length", "offset", "sigma", "floor"], 4)
    s, n = r.series(x), P._len(n)
    s.push(num(src))
    w = s.window(n)
    if not w:
        return None
    m = num(off) * (n - 1)
    m, d = math.floor(m) if truthy(fl) else m, n / (num(sig) or 6)
    k = [math.exp(-((i - m) ** 2) / (2 * d * d)) for i in range(n)]
    return sum(p * q for p, q in zip(k, w)) / sum(k)


@handler("ta.wpr")
def _wpr(r, x):
    n, i, b = P._len(r.argv(x, ["length"], 1)[0]), r.i, r.b
    if i + 1 < n:
        return None
    h, lo = max(b["high"][i + 1 - n:i + 1]), min(b["low"][i + 1 - n:i + 1])
    return None if h == lo else 100 * (b["close"][i] - h) / (h - lo)


@handler("ta.kc")
def _kc(r, x):
    src, n, mult, tr = r.argv(x, ["series", "length", "mult", "useTrueRange"], 3)
    n = P._len(n)
    st = r.st(x, lambda: [P.Avg(n, 2 / (n + 1), True), P.Avg(n, 2 / (n + 1), True)])
    m = st[0].push(num(src))
    d = st[1].push(r.builtin_series("ta.tr", r.i) if tr is None or truthy(tr) else r.b["high"][r.i] - r.b["low"][r.i])
    return [None] * 3 if m is None or d is None else [m, m + d * num(mult), m - d * num(mult)]


@handler("ta.bbw", "ta.kcw")
def _width(r, x):
    m, up, lo = HANDLERS[x.fn[:-1]](r, x)
    return None if not m else (up - lo) / m * (100 if x.fn == "ta.bbw" else 1)


@handler("ta.tsi")
def _tsi(r, x):
    src, a, b = r.argv(x, ["source", "short_length", "long_length"], 3)
    a, b = P._len(a), P._len(b)
    st = r.st(x, lambda: {"was": None, **{k: P.Avg(n, 2 / (n + 1), True) for k, n in (("m1", b), ("m2", a), ("a1", b), ("a2", a))}})
    v = num(src)
    was, st["was"] = st["was"], v
    if v is None or was is None:
        return None
    m, d = st["m1"].push(v - was), st["a1"].push(abs(v - was))
    m, d = (st["m2"].push(m), st["a2"].push(d)) if m is not None else (None, None)
    return m / d if m is not None and d else None


@handler("ta.cmo")
def _cmo(r, x):
    src, n = r.argv(x, ["series", "length"], 2)
    s = r.series(x)
    s.push(num(src))
    w = s.window(P._len(n) + 1)
    if not w:
        return None
    d = [b - a for a, b in zip(w, w[1:])]
    t = sum(map(abs, d))
    return 100 * sum(d) / t if t else None


@handler("ta.max", "ta.min")
def _ever(r, x):
    v, st = num(r.argv(x, ["source"], 1)[0]), r.st(x, lambda: {"v": None})
    if v is not None:
        st["v"] = v if st["v"] is None else (max if x.fn == "ta.max" else min)(v, st["v"])
    return st["v"]


@handler("ta.sar")
def _sar(r, x):
    start, inc, top = (num(q) for q in r.argv(x, ["start", "inc", "max"], 3))
    b, i = r.b, r.i
    st = r.st(x, lambda: {"sar": None, "up": True, "ep": 0.0, "af": start})
    if i == 0:
        return None
    h, lo = b["high"][i], b["low"][i]
    if st["sar"] is None:
        st["up"] = b["close"][i] > b["close"][i - 1]
        st["sar"], st["ep"], st["af"] = (b["low"][i - 1], h, start) if st["up"] else (b["high"][i - 1], lo, start)
        first = True
    else:
        st["sar"] += st["af"] * (st["ep"] - st["sar"])
        first = False
    if st["up"] and st["sar"] > lo:
        st.update(up=False, sar=max(h, st["ep"]), ep=lo, af=start)
        first = True
    elif not st["up"] and st["sar"] < h:
        st.update(up=True, sar=min(lo, st["ep"]), ep=h, af=start)
        first = True
    if not first and (h > st["ep"] if st["up"] else lo < st["ep"]):
        st.update(ep=h if st["up"] else lo, af=min(st["af"] + inc, top))
    past = b["low" if st["up"] else "high"][max(0, i - 1 - (i > 1)):i]
    st["sar"] = min(st["sar"], *past) if st["up"] else max(st["sar"], *past)
    return st["sar"]


# ---------------------------------------------------------------------------------------------------- time and timeframes
MINUTES_TF = {v: k for k, v in reversed(list(PS.TF_MINUTES.items()))}


def timeframe(tf, chart):
    """("m", 15), ("D", 1), ("W", 1) or ("M", 3)."""
    s = str(tf or "").strip()
    if not s:
        s = {"1d": "D", "1wk": "W", "1mo": "M"}.get(chart) or str(PS.TF_MINUTES.get(chart, "D"))
    if s.isdigit() and int(s) >= 1:
        return ("D", 1) if int(s) == 1440 else ("m", int(s))
    m = re.fullmatch(r"(\d*)([DWM])", s)
    if not m or (m[2] in "DW" and int(m[1] or 1) != 1) or int(m[1] or 1) < 1:
        raise PineError(f'the timeframe "{s}" is not supported: use minutes ("15", "60", "240"), "D", "W", "M", "3M" or "12M"')
    return m[2], int(m[1] or 1)


def period(t, tf):
    """Which candle of a timeframe the moment t (seconds) falls in: a number that grows with time."""
    unit, n = tf
    day, minute = divmod(int(t) + IST, 86400)
    if unit == "m":
        return day * 1440 + OPEN + (minute // 60 - OPEN) // n * n
    if unit == "D":
        return day
    if unit == "W":
        return (day + 3) // 7                                # 1 January 1970 was a Thursday
    d = _time.gmtime(day * 86400)
    return (d.tm_year * 12 + d.tm_mon - 1) // n


def begins(k, tf):
    """When candle k of a timeframe begins, in seconds."""
    unit, n = tf
    if unit == "m":
        return k * 60 - IST
    if unit == "M":
        y, m = divmod(k * n, 12)
        k = calendar.timegm((y, m + 1, 1, 0, 0, 0)) // 86400
    elif unit == "W":
        k = k * 7 - 3
    return k * 86400 + OPEN * 60 - IST


def _in_session(t, s, z):
    d = _when(t * 1000, z)
    hours, _, days = str(s).partition(":")
    if days and str((d.weekday() + 1) % 7 + 1) not in days:
        return False
    now = d.hour * 60 + d.minute
    for part in hours.split(","):
        m = re.fullmatch(r"(\d\d)(\d\d)-(\d\d)(\d\d)", part.strip())
        if not m:
            raise PineError(f'a session reads "0915-1530", not "{part}"')
        a, b = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
        if (a <= now < b) if a < b else (now >= a or now < b):
            return True
    return False


@handler("time", "time_close")
def _t_time(r, x):
    a = bind(r, x, ["timeframe", "session", "timezone", "bars_back", "timeframe_bars_back"] if not isinstance(r.quiet(x.args[0][2]) if len(x.args[0]) > 2 else None, (int, float))
             else ["timeframe", "session", "bars_back", "timezone"])
    i = r.i - whole(a.get("bars_back") or 0)
    if not 0 <= i < r.n:
        return None
    t = r.b["time"][i]
    zone = a.get("timezone")
    if zone in SWAP.get()[0]:
        zone = None                                   # a zone read as India's (the default, or found by auto_swap)
    if a.get("session") and a["session"] not in ("regular", "extended") and zone and r.tz_auto and not INDIAN.get():
        key = (str(a["session"]), str(zone), int(t) // (86400 * 28))
        swap = r.tz_seen.get(key)
        if swap is None:
            swap = r.tz_seen[key] = _zone(zone) != ZONE and _never_in_market_hours(t, a["session"], zone)
        if swap:
            r.warn(f'The session {a["session"]} in {zone} never falls in NSE hours, so it is read as Indian time. To read it as written, choose "As written" under Time zones in the settings')
            zone = None
    if a.get("session") and a["session"] not in ("regular", "extended") and not _in_session(t, a["session"], zone):
        return None
    tf = timeframe(a.get("timeframe"), r.tf)
    if tf == timeframe("", r.tf):
        return r.builtin_series(x.fn, i)
    k = period(t, tf)
    if x.fn == "time":
        return begins(k, tf) * 1000
    shut = (15 * 60 + 30) * 60 - IST
    if tf[0] == "m":
        return min(begins(k + tf[1], tf), (k // 1440) * 86400 + shut) * 1000
    day = (begins(k + 1, tf) + IST) // 86400 - 1
    return (day * 86400 + shut) * 1000


@handler("timeframe.change")
def _t_change(r, x):
    tf = timeframe(r.argv(x, ["timeframe"], 1)[0], r.tf)
    return r.i == 0 or period(r.b["time"][r.i], tf) != period(r.b["time"][r.i - 1], tf)


@handler("timeframe.in_seconds")
def _t_secs(r, x):
    unit, n = timeframe(r.argv(x, ["timeframe"])[0], r.tf)
    return n * {"m": 60, "D": 86400, "W": 604800, "M": 2628003}[unit]


@fn("timestamp", ["a", "b", "c", "d", "e", "f", "g"], 1)
def _timestamp(*a):
    if isinstance(a[0], str) and a[1] is None:
        s = a[0].strip()
        for f in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d %b %Y %H:%M", "%d %B %Y %H:%M", "%d %b %Y", "%d %B %Y", "%b %d %Y"):
            m = re.fullmatch(r"(.*?)\s*(?:(?:GMT|UTC)?([+-]\d\d):?(\d\d)|Z)?", s)
            try:
                d = datetime.datetime.strptime(m[1] if "%" in f else s, f)
            except ValueError:
                continue
            off = int(m[2]) * 60 + (int(m[3]) if m[2][0] == "+" else -int(m[3])) if m[2] else 0
            return (calendar.timegm(d.timetuple()) - off * 60) * 1000
        raise PineError(f'the date "{s}" is not understood: write it like "2026-12-30 09:15"')
    z = None
    if isinstance(a[0], str):
        z, a = a[0], a[1:]
    y, mo, d, h, mi, s = (whole(q) if q is not None else w for q, w in zip((*a, None), (0, 1, 1, 0, 0, 0)))
    try:
        local = datetime.datetime(y + (mo - 1) // 12, (mo - 1) % 12 + 1, 1) + datetime.timedelta(days=d - 1, hours=h, minutes=mi, seconds=s)
        return int(local.replace(tzinfo=ZONE if z in SWAP.get()[0] else _zone(z)).timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        raise PineError("that date does not exist") from None


for _q, _f in {"hour": lambda d: d.hour, "minute": lambda d: d.minute, "second": lambda d: d.second, "dayofweek": lambda d: (d.weekday() + 1) % 7 + 1, "dayofmonth": lambda d: d.day,
               "month": lambda d: d.month, "year": lambda d: d.year, "weekofyear": lambda d: d.isocalendar()[1]}.items():
    fn(_q, ["time", "timezone"], 1)(lambda t, z, f=_f: None if num(t) is None else f(_when(num(t), z)))


def _day_edge(r, step):
    j = r.i + step
    return not 0 <= j < r.n or (r.b["time"][j] + IST) // 86400 != (r.b["time"][r.i] + IST) // 86400


NAMES = {"last_bar_time": lambda r: r.b["time"][-1] * 1000, "timenow": lambda r: r.b["time"][-1] * 1000, "second": lambda r: 0,
         "weekofyear": lambda r: _when(r.b["time"][r.i] * 1000).isocalendar()[1],
         "time_tradingday": lambda r: (r.b["time"][r.i] + IST) // 86400 * 86400000,
         "session.ismarket": lambda r: True, "session.ispremarket": lambda r: False, "session.ispostmarket": lambda r: False,
         "session.isfirstbar": lambda r: _day_edge(r, -1), "session.isfirstbar_regular": lambda r: _day_edge(r, -1),
         "session.islastbar": lambda r: _day_edge(r, 1), "session.islastbar_regular": lambda r: _day_edge(r, 1),
         "barstate.islastconfirmedhistory": lambda r: r.i == max(0, r.n - 2), "timeframe.isminutes": lambda r: r.tf not in ("1d", "1wk", "1mo"),
         "timeframe.isdwm": lambda r: r.tf in ("1d", "1wk", "1mo"), "timeframe.main_period": lambda r: r.name("timeframe.period", None),
         "syminfo.root": lambda r: r.b.get("sym", ""), "syminfo.description": lambda r: r.b.get("sym", ""), "syminfo.main_tickerid": lambda r: r.b.get("sym", ""),
         "chart.left_visible_bar_time": lambda r: r.b["time"][0] * 1000, "chart.right_visible_bar_time": lambda r: r.b["time"][-1] * 1000,
         "chart.bg_color": lambda r: WHITE, "chart.fg_color": lambda r: Color(19, 23, 34), "ask": lambda r: None, "bid": lambda r: None,
         "ta.accdist": lambda r: r.pre("ta.accdist")[r.i], "ta.pvt": lambda r: r.pre("ta.pvt")[r.i],
         **{f"{k}.all": lambda r, k=k: Arr(r.draw.get(k, [])) for k in ("line", "label", "box", "linefill", "polyline", "table")}}
HISTORY = {"ta.vwap": lambda r, j: r.pre("ta.vwap")[j], "ta.obv": lambda r, j: r.pre("ta.obv")[j], "ta.accdist": lambda r, j: r.pre("ta.accdist")[j],
           "ta.pvt": lambda r, j: r.pre("ta.pvt")[j], "barstate.isfirst": lambda r, j: j == 0, "last_bar_index": lambda r, j: r.n - 1}


def running(b, nm):
    """ta.accdist and ta.pvt over all the candles."""
    out, acc = [], 0.0
    for i in range(len(b["close"])):
        h, lo, c, v = b["high"][i], b["low"][i], b["close"][i], b["volume"][i]
        if nm == "ta.accdist":
            acc += (2 * c - h - lo) / (h - lo) * v if h != lo else 0
        elif i and b["close"][i - 1]:
            acc += (c / b["close"][i - 1] - 1) * v
        out.append(acc)
    return out


# ---------------------------------------------------------------------------------------------------- other timeframes and stocks
@handler("ticker.new", "ticker.standard")
def _ticker(r, x):
    a = r.argv(x, ["prefix", "ticker", "session", "adjustment"], 1)
    return a[1] or a[0]


def _symbol(s, own):
    s = str(s or own).split(":")[-1].strip().upper()
    return {"NIFTY50": "NIFTY", "CNXNIFTY": "NIFTY", "NIFTY 50": "NIFTY", "BANKNIFTY1!": "BANKNIFTY", "NIFTY1!": "NIFTY"}.get(s, s)


def _table(df):
    """A stored table of candles as rows [time, open, high, low, close, volume]."""
    if df is None or not len(df):
        return []
    ix = df.index if df.index.tz is not None else df.index.tz_localize("Asia/Kolkata")
    sec = (ix.tz_convert("UTC").tz_localize(None).values.astype("datetime64[s]").astype("int64")).tolist()
    return [[t, *q] for t, q in zip(sec, df[["open", "high", "low", "close", "volume"]].astype(float).fillna(0).values.tolist())]


def _gather(rows, tf):
    """Candles joined into larger ones: ({period: row}, in order)."""
    out = {}
    for t, o, h, lo, c, v in rows:
        k = period(t, tf)
        q = out.get(k)
        if q is None:
            out[k] = [begins(k, tf) if tf[0] == "m" else (t + IST) // 86400 * 86400 + OPEN * 60 - IST, o, h, lo, c, v]
        else:
            q[2], q[3], q[4], q[5] = max(q[2], h), min(q[3], lo), c, q[5] + v
    return out


def _candles(r, sym, tf):
    """A stock's candles in another timeframe. This chart's own stock: from the chart, and further back from the stored days."""
    from lab import bars as B
    from . import pinefull as F
    if sym.endswith("#NA"):
        return {}
    if sym.endswith("#HA"):
        return F.heikinashi(_candles(r, sym[:-3], tf))
    own = sym == _symbol("", r.b.get("sym", ""))
    chart = [list(q) for q in zip(*(r.b[k] for k in ("time", "open", "high", "low", "close", "volume")))] if own else []
    if tf[0] == "m":
        step = PS.TF_MINUTES.get(r.tf)
        if own:
            if step is None or tf[1] % step:
                raise PineError(f"request.security() asks for {tf[1]}-minute candles, which cannot be made from this chart's")
            return _gather(chart, tf)
        if tf[1] % 5:
            raise PineError(f"{tf[1]}-minute candles of {sym} are not stored")
        return _gather(_table(B.load(sym, "5m")), tf)
    if own and timeframe("", r.tf)[0] != "m":
        order = "DWM"
        if order.index(tf[0]) < order.index(timeframe("", r.tf)[0]):
            raise PineError("request.security() asks for candles smaller than the chart's")
        return _gather(chart, tf)
    days = _gather(chart, ("D", 1))
    days.update(_gather(_table(r.data._load(sym) if r.data is not None and sym else None), ("D", 1)))      # the exchange's own day, where it is stored
    return _gather([days[k] for k in sorted(days)], tf)


def _other(r, sym, tf, got=None):
    """The whole script run on another timeframe: (that run, each of its candles' period)."""
    got = _candles(r, sym, tf) if got is None else got
    keys = sorted(got)
    if not keys:
        r.warn(f"request.security() is empty: {sym or 'this stock'} has no prices stored for that timeframe")
        return None, []
    rows = [got[k] for k in keys][-P.MAX_BARS:]
    bars = {k: [q[i] for q in rows] for i, k in enumerate(("time", "open", "high", "low", "close", "volume"))}
    name = {"D": "1d", "W": "1wk", "M": "1mo"}.get(tf[0]) or MINUTES_TF.get(tf[1], f"{tf[1]}m")
    s = P.Run(r.tree, {**bars, "sym": sym}, name)
    s.lazy, s.over, s.rec, s.t0, s.steps = r.lazy, r.over, {}, r.t0, r.steps
    s.data = PD.Data(sym, name, PS.TF_MINUTES.get(name)).over(bars["time"])
    if r.data is not None:
        s.data._load, s.data._n5 = r.data._load, r.data._n5
    if r.book is not None:
        s.book = PS.Book({**bars, "sym": sym}, name)
    s.execute()
    r.steps = s.steps
    return s, keys[-P.MAX_BARS:]


@handler("request.security")
def _security(r, x):
    names = ["symbol", "timeframe", "expression", "gaps", "lookahead", "ignore_invalid_symbol", "currency", "calc_bars_count"]
    pos, kw = x.args
    node = {**dict(zip(names, pos)), **kw}
    if not {"symbol", "timeframe", "expression"} <= set(node) or not set(node) <= set(names):
        raise PineError("request.security() needs a symbol, a timeframe and an expression")
    want = node["expression"]
    if r.rec is not None:                                    # this is the run on the other timeframe: here the value is worked out
        v = r.ev(want)
        r.rec.setdefault((r.ctx, x.id), {})[r.i] = v
        return v
    sym, tf = _symbol(r.ev(node["symbol"]), r.b.get("sym", "")), timeframe(r.ev(node["timeframe"]), r.tf)
    if sym == _symbol("", r.b.get("sym", "")) and tf == timeframe("", r.tf):
        return r.ev(want)
    key = (sym, tf)
    if key not in r.sec:
        r.sec[key] = _other(r, sym, tf)
    run, keys = r.sec[key]
    got = run.rec.get((r.ctx, x.id), {}) if run else {}
    empty = [None] * len(next((v for v in got.values() if isinstance(v, list)), want.items if want.k == "tuple" else [])) or None
    now = period(r.b["time"][r.i], tf)
    k = bisect.bisect_right(keys, now) - 1
    last = r.i == r.n - 1 or period(r.b["time"][r.i + 1], tf) != now
    if k >= 0 and keys[k] == now and not last and not truthy(r.ev(node["lookahead"]) if "lookahead" in node else False):
        k -= 1                                               # that candle is still being made: the one before it
    if "gaps" in node and truthy(r.ev(node["gaps"])) and not last:
        return empty
    return got.get(k, empty) if k >= 0 else empty
