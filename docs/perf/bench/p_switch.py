"""Experiment: a longer GIL switch interval (50 ms instead of 5 ms)."""
def apply():
    import sys
    sys.setswitchinterval(0.05)
