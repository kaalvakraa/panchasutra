"""ps/xai.fit as it is, against the same fit with g[idx]/h[idx] taken once per node and the bins stored column by
column (synthetic 400,000 rows x 20 inputs, 30 trees)."""
import os, sys, time, types
sys.path.insert(0, "/home/claude/work/cpu/dev-repo"); os.environ["PANCHASUTRA_DATA"] = "/tmp/gbt-data"
import numpy as np
from ps import xai as X
rng = np.random.default_rng(0)
Xs = rng.normal(size=(400_000, 20)); y = (Xs[:, 0] + rng.normal(size=400_000) > 0).astype(float)

def _grow2(B, edges, g, h, idx, depth, max_depth, min_leaf, lam, lr, tree):
    pos = len(tree["f"])
    gi, hi = g[idx], h[idx]
    G, H = gi.sum(), hi.sum()
    for k in ("f", "t", "l", "r"):
        tree[k].append(-1)
    tree["v"].append(float(-G / (H + lam) * lr)); tree["c"].append(float(len(idx)))
    if depth >= max_depth or len(idx) < 2 * min_leaf:
        return pos
    best = (0.0, None, None); base = G * G / (H + lam); n = len(idx)
    for j in range(B.shape[1]):
        nb = len(edges[j]) + 1
        if nb < 2:
            continue
        bj = B[:, j][idx]
        cs = np.bincount(bj, minlength=nb).cumsum()[:-1]
        ok = (cs >= min_leaf) & (n - cs >= min_leaf)
        if not ok.any():
            continue
        gs = np.bincount(bj, weights=gi, minlength=nb).cumsum()[:-1]
        hs = np.bincount(bj, weights=hi, minlength=nb).cumsum()[:-1]
        gain = gs ** 2 / (hs + lam) + (G - gs) ** 2 / (H - hs + lam) - base
        gain[~ok] = -np.inf
        b = int(np.argmax(gain))
        if gain[b] > best[0]:
            best = (float(gain[b]), j, b)
    if best[1] is None:
        return pos
    j, b = best[1], best[2]
    go_left = B[:, j][idx] <= b
    tree["f"][pos], tree["t"][pos] = j, float(edges[j][b])
    tree["l"][pos] = _grow2(B, edges, g, h, idx[go_left], depth + 1, max_depth, min_leaf, lam, lr, tree)
    tree["r"][pos] = _grow2(B, edges, g, h, idx[~go_left], depth + 1, max_depth, min_leaf, lam, lr, tree)
    return pos

c = time.process_time(); m1 = X.fit(Xs, y, trees=30); t1 = time.process_time() - c
orig_bins = X._bins
X._bins = lambda Xa, n=64: (lambda Be: (np.asfortranarray(Be[0]), Be[1]))(orig_bins(Xa, n))
X._grow = _grow2
c = time.process_time(); m2 = X.fit(Xs, y, trees=30); t2 = time.process_time() - c
same = all(a["f"] == b["f"] and np.allclose(a["v"], b["v"]) for a, b in zip(m1["trees"], m2["trees"]))
print(f"fit, 30 trees: as is {t1:.1f} s CPU; hoisted + column-major {t2:.1f} s CPU; identical trees: {same}")
idx = rng.choice(400_000, 100_000, replace=False)
c = time.process_time(); X.fit(Xs[idx], y[idx], trees=30); t3 = time.process_time() - c
print(f"same on a 100,000-row sample: {t3:.1f} s CPU")
