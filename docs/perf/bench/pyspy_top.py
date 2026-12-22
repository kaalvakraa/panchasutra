"""Summarise py-spy raw (collapsed) output: per thread, inclusive time per repository function, self time per function.
    python pyspy_top.py FILE [N] [wall_seconds]"""
import collections
import re
import sys

path = sys.argv[1]
N = int(sys.argv[2]) if len(sys.argv) > 2 else 25
rate = 100.0
threads = collections.Counter()
incl = collections.defaultdict(collections.Counter)
selfc = collections.Counter()
incl_all = collections.Counter()
total = 0
for line in open(path):
    line = line.rstrip("\n")
    if not line:
        continue
    stack, _, n = line.rpartition(" ")
    n = int(n)
    frames = stack.split(";")
    th = re.sub(r"^thread \(\d+\): ", "", frames[0])
    frames = frames[1:]
    total += n
    threads[th] += n
    seen = set()
    for f in frames:
        fn = re.sub(r":\d+\)$", ")", f)
        if fn in seen:
            continue
        seen.add(fn)
        incl[th][fn] += n
        incl_all[fn] += n
    if frames:
        selfc[re.sub(r":\d+\)$", ")", frames[-1])] += n
print(f"samples {total} (= {total / rate:.1f} CPU-seconds at {rate:.0f} Hz)")
print("\n== CPU per thread")
for th, n in threads.most_common(12):
    print(f"{n / rate:8.1f} s  {100 * n / total:5.1f}%  {th}")
print("\n== inclusive, repository code (ps/, lab/, sm/, sx/, app.py)")
for fn, n in incl_all.most_common(400):
    if re.search(r"\((ps|lab|sm|sx)/|\(app\.py", fn):
        print(f"{n / rate:8.1f} s  {100 * n / total:5.1f}%  {fn}")
        N -= 1
        if N <= 0:
            break
print("\n== self time (top 25)")
for fn, n in selfc.most_common(25):
    print(f"{n / rate:8.1f} s  {100 * n / total:5.1f}%  {fn}")
