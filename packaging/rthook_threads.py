# PyInstaller runtime hook: runs before engine.py's first import, so numpy's maths libraries start with one thread.
# Forced, not defaulted: a user-wide OMP_NUM_THREADS must not win. PANCHASUTRA_BLAS_THREADS changes it.
import os
_n = os.environ.get("PANCHASUTRA_BLAS_THREADS", "1").strip()
_n = _n if _n.isdigit() and int(_n) >= 1 else "1"
for _k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
           "NUMEXPR_MAX_THREADS", "GOTO_NUM_THREADS"):
    os.environ[_k] = _n
