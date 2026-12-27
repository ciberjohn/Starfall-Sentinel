"""Tells interference clicks from echoes by how long the signal holds.

Shared by detector.py (labels events) and dashboard.py (rates curves), so the
two can never disagree about the same event.
"""

RAISED_DB = 2.0      # well clear of the noise in a 10 ms sample (~0.2 dB rms)
CLICK_MAX_MS = 20.0  # a click fills one 10 ms sample, or two if it straddles


def longest_hold_ms(above, sample_ms):
    """Longest unbroken stretch with the signal raised above the floor."""
    best = run = 0
    for db in above:
        run = run + 1 if db >= RAISED_DB else 0
        best = max(best, run)
    return best * sample_ms


def is_click(above, sample_ms):
    """True if the signal never holds longer than a click, however strong it
    is and however many clicks there are. `above` is dB over the floor, one
    value per curve sample. Samples slower than CLICK_MAX_MS cannot show the
    difference, so nothing is called a click then."""
    return 0 < longest_hold_ms(above, sample_ms) <= CLICK_MAX_MS
