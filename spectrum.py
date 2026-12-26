#!/usr/bin/env python3
"""Doppler spectra for the Echoes-style waterfalls - pure stdlib.

rtl_fm's AM mode throws the signal's phase away, so a waterfall cannot be
made from it. The detector therefore reads raw IQ (rtl_fm -M raw) and uses
it twice: magnitude() reproduces rtl_fm's own AM output sample for sample
(so detection levels and thresholds are unchanged), and SpectrumAnalyser
turns the same samples into one power spectrum per detection window.

Files written (one byte per frequency bin, base64 per row):
  live_spectrum.csv    epoch_ms,row      rolling, newest LIVE_ROWS_KEEP rows
  live_spectrum.json   scale of those rows (see SpectrumAnalyser.meta)
  ping_spectra/<curve stem>.json.gz      one per event: meta + t_ms + rows
"""

import base64
import cmath
import gzip
import json
import math
import os
import time
from collections import deque

# byte value -> dB: DB_MIN + value * DB_STEP  (covers -30 .. +97.5 dB)
DB_MIN = -30.0
DB_STEP = 0.5
LIVE_ROWS_KEEP = 1200      # 10 min at the default 2 rows/s


def am_scale(sample_rate):
    """rtl_fm's AM output gain at this rate (optimal_settings(), rtl_fm.c)."""
    downsample = 1000000 // sample_rate + 1
    return max(1, (1 << 15) // (128 * downsample))


def magnitude(i_samples, q_samples, scale):
    """Same integer arithmetic as rtl_fm's am_demod()."""
    sqrt = math.sqrt
    return [int(sqrt(i * i + q * q)) * scale
            for i, q in zip(i_samples, q_samples)]


class SpectrumAnalyser:
    """Hann-windowed FFT of the head of each detection window, cropped to
    +/- span_hz around the tuned frequency."""

    def __init__(self, sample_rate, window_samples, span_hz, scale=1):
        n = 1
        while n * 2 <= window_samples:
            n *= 2
        self.n = n
        self.df = sample_rate / n
        half = max(4, min(n // 2 - 1, int(round(span_hz / self.df))))
        self.half = half
        self.bins = 2 * half + 1
        self._win = [0.5 - 0.5 * math.cos(2 * math.pi * k / n)
                     for k in range(n)]
        # a full-scale tone reads the same dB as its AM level
        self._db_offset = 20 * math.log10(scale / sum(self._win))
        self._twiddles = {}
        m = 2
        while m <= n:
            self._twiddles[m] = [cmath.exp(-2j * math.pi * k / m)
                                 for k in range(m // 2)]
            m *= 2

    def meta(self):
        return {"f0_hz": round(-self.half * self.df, 3),
                "df_hz": round(self.df, 6), "bins": self.bins,
                "db_min": DB_MIN, "db_step": DB_STEP}

    def _fft(self, x):
        n = len(x)
        if n == 1:
            return x
        if n == 2:
            return [x[0] + x[1], x[0] - x[1]]
        even = self._fft(x[::2])
        odd = [w * b for w, b in zip(self._twiddles[n], self._fft(x[1::2]))]
        return ([a + b for a, b in zip(even, odd)]
                + [a - b for a, b in zip(even, odd)])

    def row(self, i_samples, q_samples):
        """One spectrum as bytes, lowest frequency first."""
        spec = self._fft([complex(i * w, q * w) for i, q, w
                          in zip(i_samples, q_samples, self._win)])
        log10, base = math.log10, self._db_offset - DB_MIN
        out = bytearray()
        for c in spec[-self.half:] + spec[:self.half + 1]:
            p = c.real * c.real + c.imag * c.imag
            v = (10 * log10(p) + base) / DB_STEP if p > 0 else 0
            out.append(0 if v < 0 else 255 if v > 255 else int(v + 0.5))
        return bytes(out)


class LiveSpectrumWriter:
    """Appends peak-held rows for the dashboard waterfall. Peak-held, so a
    ping shorter than one row still shows at full strength."""

    def __init__(self, data_dir, meta, windows_per_row):
        self.path = os.path.join(data_dir, "live_spectrum.csv")
        self.per_row = max(1, windows_per_row)
        self._held = []
        self._recent = deque(maxlen=LIVE_ROWS_KEEP)
        self._since_trim = 0
        os.makedirs(data_dir, exist_ok=True)
        # rows from an earlier run may use another scale: start clean
        self._f = open(self.path, "w")
        tmp = os.path.join(data_dir, "live_spectrum.json.tmp")
        with open(tmp, "w") as f:
            json.dump(meta, f)
        os.replace(tmp, tmp[:-len(".tmp")])

    def add(self, row):
        self._held.append(row)
        if len(self._held) < self.per_row:
            return
        peak = bytes(map(max, *self._held)) if len(self._held) > 1 else row
        self._held = []
        line = f"{int(time.time() * 1000)},{base64.b64encode(peak).decode()}\n"
        self._recent.append(line)
        self._since_trim += 1
        if self._since_trim >= LIVE_ROWS_KEEP:
            self._since_trim = 0
            self._f.close()
            with open(self.path + ".tmp", "w") as f:
                f.writelines(self._recent)
            os.replace(self.path + ".tmp", self.path)
            self._f = open(self.path, "a")
        else:
            self._f.write(line)
            self._f.flush()

    def close(self):
        self._f.close()


def event_path(spectrum_dir, curve_file):
    return os.path.join(spectrum_dir,
                        os.path.splitext(curve_file)[0] + ".json.gz")


def save_event(spectrum_dir, curve_file, meta, rows):
    """rows: [(t_ms, bytes)], t_ms on the same clock as the curve CSV."""
    os.makedirs(spectrum_dir, exist_ok=True)
    path = event_path(spectrum_dir, curve_file)
    doc = dict(meta, t_ms=[t for t, _ in rows],
               rows=[base64.b64encode(r).decode() for _, r in rows])
    with gzip.open(path, "wt", compresslevel=6) as f:
        json.dump(doc, f)
    return path


def load_event(spectrum_dir, curve_file):
    """The saved document, or None (older events have no spectrum)."""
    try:
        with gzip.open(event_path(spectrum_dir, curve_file), "rt") as f:
            return json.load(f)
    except (OSError, EOFError, ValueError):
        return None


def prune_events(spectrum_dir, retention_days):
    """Delete event spectra older than retention_days (0 = keep forever)."""
    if retention_days <= 0 or not os.path.isdir(spectrum_dir):
        return 0
    cutoff = time.time() - retention_days * 86400.0
    removed = 0
    for name in os.listdir(spectrum_dir):
        if not name.endswith(".json.gz"):
            continue
        path = os.path.join(spectrum_dir, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
                removed += 1
        except OSError:
            pass
    return removed
