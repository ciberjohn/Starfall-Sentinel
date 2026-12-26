#!/usr/bin/env python3
"""Fill a data directory with simulated events, as the live detector would.

Usage: python3 tests/make_station_data.py DATA_DIR
"""

import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make(data_dir):
    with tempfile.TemporaryDirectory() as tmp:
        iq = os.path.join(tmp, "sim.iq")
        subprocess.run([sys.executable, os.path.join(REPO, "simulate.py"),
                        "--out-iq", iq], check=True)
        with open(iq, "rb") as f:
            subprocess.run(
                [sys.executable, os.path.join(REPO, "detector.py"),
                 "--source", "stdin", "--stdin-format", "iq",
                 "--log", os.path.join(data_dir, "pings.csv"),
                 "--live-out", os.path.join(data_dir, "live.csv")],
                stdin=f, check=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    make(sys.argv[1])
