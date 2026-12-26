#!/usr/bin/env python3
"""Render event charts with curve_plot.py and check they are real PNGs.

Runs curve_plot.py as a separate process, so a missing import fails here
instead of silently dropping the chart from Discord alerts. Standard library
only. Usage: python3 tests/check_chart.py [OUT_DIR]
"""

import glob
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

from make_station_data import REPO, make


def check_png(path):
    """Decode the PNG in full; return (width, height, distinct colours)."""
    with open(path, "rb") as f:
        data = f.read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "bad PNG signature"
    pos, chunks = 8, []
    while pos < len(data):
        size, tag = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + size]
        crc, = struct.unpack(">I", data[pos + 8 + size:pos + 12 + size])
        assert len(body) == size and crc == zlib.crc32(tag + body), f"bad {tag} chunk"
        chunks.append((tag, body))
        pos += 12 + size
    assert chunks[0][0] == b"IHDR" and chunks[-1][0] == b"IEND", "bad chunk order"
    w, h, depth, colour = struct.unpack(">IIBB", chunks[0][1][:10])
    assert (depth, colour) == (8, 2), "expected 8-bit RGB"
    raw = zlib.decompress(b"".join(b for t, b in chunks if t == b"IDAT"))
    stride = w * 3 + 1
    assert len(raw) == stride * h, "pixel data has the wrong length"
    rows = [raw[y * stride + 1:(y + 1) * stride] for y in range(h)]
    return w, h, len({r[x:x + 3] for r in rows for x in range(0, w * 3, 3)})


def main():
    with tempfile.TemporaryDirectory() as tmp:
        out_dir = sys.argv[1] if len(sys.argv) > 1 else tmp
        os.makedirs(out_dir, exist_ok=True)
        data = os.path.join(tmp, "data")
        make(data)
        curve = sorted(glob.glob(os.path.join(data, "ping_curves", "*.csv")))[0]
        # a copy with no ping_spectra beside it takes the profile-only path
        plain = os.path.join(tmp, "plain", "ping_curves", os.path.basename(curve))
        os.makedirs(os.path.dirname(plain))
        shutil.copy(curve, plain)
        # a waterfall uses a continuous colour scale, a plain profile does not
        for name, src, min_colours in (("waterfall", curve, 50), ("profile", plain, 5)):
            out = os.path.join(out_dir, name + ".png")
            subprocess.run([sys.executable, os.path.join(REPO, "curve_plot.py"),
                            src, out], check=True)
            w, h, colours = check_png(out)
            assert colours >= min_colours, f"{name}: only {colours} colours drawn"
            print(f"PASS: {name}.png is a valid {w}x{h} PNG, {colours} colours")


if __name__ == "__main__":
    main()
