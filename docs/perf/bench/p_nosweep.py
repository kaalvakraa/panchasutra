"""Experiment: HEAL.sweep does nothing (is it the sweep that starts the heavy phase?)."""
def apply():
    from ps import heal as HEAL
    HEAL.sweep = lambda *a, **k: {"gaps": [], "apart": []}
