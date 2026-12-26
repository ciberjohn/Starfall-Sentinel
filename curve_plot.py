#!/usr/bin/env python3
"""Event PNG renderer, in the style of the Echoes meteor-scatter software.

Pure stdlib. Renders one event for the Discord attachment: a waterfall
(Doppler across, time upwards) beside its power profile, both on the same
time axis. The profile is S-N (orange) with the thresholds that start (yellow)
and end (green) an event. Events without a saved spectrum get the
profile alone, time running across.

Usage:
  python3 curve_plot.py data/ping_curves/CURVE.csv [out.png]
  (importable: plot_curve(csv_path, out_path=None, ...) -> png path)
"""

import base64
import csv
import math
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spectrum  # noqa: E402

BG = (0, 0, 0)
GRID = (48, 48, 48)
FRAME = (105, 105, 105)
TEXT = (200, 200, 200)
OVERLAY = (0, 110, 110)
DIFF = (255, 140, 0)
START = (255, 255, 0)
END = (0, 255, 0)

# Echoes' own waterfall colours, blended here into a continuous scale.
# Keep in step with static/echoes.js.
PALETTE = [(0, 0, 0), (0, 0, 255), (128, 0, 128), (255, 165, 0),
           (255, 255, 0), (255, 255, 255)]
RANGE_DB = 40.0  # colour scale: median (noise) = black, +RANGE_DB = white

# 5x7 glyphs, one 5-bit row per entry - only what the axis labels need
FONT = {
    "0": (14, 17, 19, 21, 25, 17, 14), "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31), "3": (31, 2, 4, 2, 1, 17, 14),
    "4": (2, 6, 10, 18, 31, 2, 2), "5": (31, 16, 30, 1, 1, 17, 14),
    "6": (6, 8, 16, 30, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14), "9": (14, 17, 17, 15, 1, 2, 12),
    "+": (0, 4, 4, 31, 4, 4, 0), "-": (0, 0, 0, 31, 0, 0, 0),
    ".": (0, 0, 0, 0, 0, 12, 12), " ": (0,) * 7,
    "B": (30, 17, 17, 30, 17, 17, 30), "D": (28, 18, 17, 17, 17, 18, 28),
    "E": (31, 16, 16, 30, 16, 16, 31), "H": (17, 17, 17, 31, 17, 17, 17),
    "L": (16, 16, 16, 16, 16, 16, 31), "N": (17, 25, 21, 19, 17, 17, 17),
    "O": (14, 17, 17, 17, 17, 17, 14), "P": (30, 17, 17, 30, 16, 16, 16),
    "R": (30, 17, 17, 30, 20, 18, 17), "S": (15, 16, 16, 14, 1, 1, 30),
    "Z": (31, 1, 2, 4, 8, 16, 31), "s": (0, 0, 15, 16, 14, 1, 30),
}


class Image:
    def __init__(self, width, height):
        self.w, self.h = width, height
        self.px = bytearray(bytes(BG) * (width * height))

    def dot(self, x, y, color):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i:i + 3] = bytes(color)

    def line(self, x0, y0, x1, y1, color, thick=1):
        n = max(1, math.ceil(max(abs(x1 - x0), abs(y1 - y0))))
        for i in range(n + 1):
            x = int(x0 + (x1 - x0) * i / n)
            y = int(y0 + (y1 - y0) * i / n)
            for t in range(thick):
                self.dot(x + t, y, color)
                self.dot(x, y + t, color)

    def dashes(self, x0, y0, x1, y1, color):
        """Horizontal or vertical dashed line."""
        for i in range(int(max(x1 - x0, y1 - y0))):
            if i % 7 < 3:
                self.dot(int(x0) + (i if x1 > x0 else 0),
                         int(y0) + (i if y1 > y0 else 0), color)

    def frame(self, x, y, w, h):
        self.line(x, y, x + w, y, FRAME)
        self.line(x, y + h, x + w, y + h, FRAME)
        self.line(x, y, x, y + h, FRAME)
        self.line(x + w, y, x + w, y + h, FRAME)

    def text(self, x, y, s, color=TEXT, align="left", scale=2):
        """align is relative to x; y is the vertical centre."""
        width = (len(s) * 6 - 1) * scale
        x -= {"left": 0, "center": width // 2, "right": width}[align]
        y -= 7 * scale // 2
        for ch in s:
            for ry, bits in enumerate(FONT[ch]):
                for rx in range(5):
                    if bits >> (4 - rx) & 1:
                        for k in range(scale * scale):
                            self.dot(int(x) + rx * scale + k % scale,
                                     int(y) + ry * scale + k // scale, color)
            x += 6 * scale

    def save(self, path):
        def chunk(tag, data):
            body = tag + data
            return (struct.pack(">I", len(data)) + body
                    + struct.pack(">I", zlib.crc32(body)))
        stride = self.w * 3
        raw = b"".join(b"\0" + self.px[y * stride:(y + 1) * stride]
                       for y in range(self.h))
        with open(path, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n"
                    + chunk(b"IHDR", struct.pack(">IIBBBBB", self.w, self.h,
                                                 8, 2, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(raw, 6))
                    + chunk(b"IEND", b""))


def parse_curve(path):
    ts, dbs, floors = [], [], []
    with open(path) as f:
        for row in csv.reader(f):
            if len(row) < 3 or not row[0].lstrip("-").isdigit():
                continue
            ts.append(float(row[0]))
            dbs.append(float(row[1]))
            floors.append(float(row[2]))
    return ts, dbs, floors


def ticks(lo, hi, target):
    """Round-numbered tick values inside [lo, hi]."""
    raw = max(1e-9, (hi - lo) / target)
    mag = 10.0 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 5, 10) if m * mag >= raw)
    k = math.ceil(lo / step - 1e-9)
    out = []
    while k * step <= hi + 1e-9:
        out.append(k * step)
        k += 1
    return out


def color_lut(rows, db_step):
    """256 RGB triplets for spectrum bytes, black at the median level."""
    hist = [0] * 256
    for r in rows:
        for v in r:
            hist[v] += 1
    half, ref, acc = sum(hist) / 2, 0, 0
    for v, n in enumerate(hist):
        acc += n
        if acc >= half:
            ref = v
            break
    lut = []
    for v in range(256):
        f = min(1.0, max(0.0, (v - ref) * db_step / RANGE_DB))
        f *= len(PALETTE) - 1
        i = min(len(PALETTE) - 2, int(f))
        lut.append(bytes(int(a + (b - a) * (f - i))
                         for a, b in zip(PALETTE[i], PALETTE[i + 1])))
    return lut


def event_start_ms(csv_path, default):
    """Trigger time on the curve's clock, from <stamp>_<start_ms>.csv."""
    tail = os.path.splitext(os.path.basename(csv_path))[0].rpartition("_")[2]
    return float(tail) if tail.isdigit() else default


def fmt(v, sign=False):
    s = f"{v:+.1f}" if sign else f"{v:.1f}"
    return "0" if float(s) == 0 else s[:-2] if s.endswith(".0") else s


def plot_curve(csv_path, out_path=None, spectrum_dir=None, threshold_db=10.0,
               end_margin_db=3.0, width=900, height=400):
    ts, dbs, floors = parse_curve(csv_path)
    if len(dbs) < 2:
        raise ValueError(f"curve {csv_path} has no data")
    if out_path is None:
        out_path = os.path.splitext(csv_path)[0] + ".png"
    if spectrum_dir is None:
        spectrum_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(csv_path))),
            "ping_spectra")
    doc = spectrum.load_event(spectrum_dir, os.path.basename(csv_path))

    img = Image(width, height)
    zero = event_start_ms(csv_path, ts[0])
    t0, t1 = ts[0], max(ts[-1], ts[0] + 1)
    diff = [d - f for d, f in zip(dbs, floors)]
    lo = min(0.0, min(diff)) - 1.0
    hi = max(threshold_db, max(diff)) + 1.0
    left, top, bottom = 76, 34, 52
    ph = height - top - bottom
    s_ticks = [(zero + s * 1000, fmt(s, sign=True))
               for s in ticks((t0 - zero) / 1000, (t1 - zero) / 1000, 6)]
    db_ticks = ticks(lo, hi, 5)

    if doc:
        rows = [base64.b64decode(r) for r in doc["rows"]]
        ww = int((width - left) * 0.60)
        px0 = left + ww + 18
        pw = width - px0 - 16
        n, st = doc["bins"], doc["t_ms"]
        lut = color_lut(rows, doc["db_step"])
        cols = [x * n // ww for x in range(ww)]

        def ty(t):
            return top + (t1 - t) / (t1 - t0) * ph

        k = len(rows) - 1
        for y in range(ph):
            t = t1 - (y + 0.5) / ph * (t1 - t0)
            while k > 0 and st[k] > t:
                k -= 1
            r = rows[k]
            i = ((top + y) * width + left) * 3
            img.px[i:i + ww * 3] = b"".join([lut[r[c]] for c in cols])
        span = n * doc["df_hz"]
        f_left = doc["f0_hz"] - doc["df_hz"] / 2
        for f in ticks(f_left, f_left + span, 6):
            x = left + (f - f_left) / span * ww
            img.line(x, top + ph, x, top + ph + 5, FRAME)
            img.dashes(x, top, x, top + ph, OVERLAY)
            if left + 24 < x < left + ww - 24:
                img.text(x, top + ph + 16, fmt(f, sign=True), align="center")
        img.text(left + ww // 2, height - 12, "DOPPLER HZ", align="center")
        img.frame(left, top, ww, ph)

        def tx(d):
            return px0 + (d - lo) / (hi - lo) * pw

        for t, label in s_ticks:
            img.line(left - 5, ty(t), left, ty(t), FRAME)
            img.dashes(left, ty(t), left + ww, ty(t), OVERLAY)
            img.line(px0, ty(t), px0 + pw, ty(t), GRID)
            img.text(left - 8, ty(t), label + "s", align="right")
        for d in db_ticks:
            img.line(tx(d), top, tx(d), top + ph, GRID)
            img.text(tx(d), top + ph + 16, fmt(d), align="center")

        def at(t, d):
            return tx(d), ty(t)
    else:
        px0, pw = left, width - left - 24

        def tx(t):
            return px0 + (t - t0) / (t1 - t0) * pw

        def dy(d):
            return top + (hi - d) / (hi - lo) * ph

        for t, label in s_ticks:
            img.line(tx(t), top, tx(t), top + ph, GRID)
            img.text(tx(t), top + ph + 16, label + "s", align="center")
        for d in db_ticks:
            img.line(px0, dy(d), px0 + pw, dy(d), GRID)
            img.text(px0 - 8, dy(d), fmt(d), align="right")

        def at(t, d):
            return tx(t), dy(d)

    def trace(vals, color, **kw):
        pts = [at(t, d) for t, d in zip(ts, vals)]
        for a, b in zip(pts, pts[1:]):
            img.line(*a, *b, color, **kw)

    trace([end_margin_db] * len(ts), END, thick=2)
    trace([threshold_db] * len(ts), START, thick=2)
    trace(diff, DIFF, thick=2)
    img.frame(px0, top, pw, ph)
    if doc:
        img.text(px0 + pw // 2, height - 12, "S-N DB", align="center")
    else:
        img.text(px0 - 8, 17, "DB", align="right")
    x = px0
    for color, label in ((DIFF, "S-N"), (START, f"+{fmt(threshold_db)}"),
                         (END, f"+{fmt(end_margin_db)}")):
        img.line(x, 16, x + 18, 16, color, thick=1)
        img.line(x, 17, x + 18, 17, color, thick=1)
        img.text(x + 26, 17, label)
        x += 26 + (len(label) + 1) * 12 + 8
    img.save(out_path)
    return out_path


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    out = plot_curve(sys.argv[1], out_path=sys.argv[2] if len(sys.argv) > 2 else None)
    print(f"[curve-plot] {out}")


if __name__ == "__main__":
    main()
