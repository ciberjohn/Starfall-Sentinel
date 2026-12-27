#!/usr/bin/env python3
"""Relabel old interference clicks in pings.csv from PING to RF-IMPULSE.

Applies the detector's current click rule (echo_shape.py) to events logged
before it existed, using each event's saved curve. An event without a curve,
or with samples too slow to tell, keeps its label. No row is removed, and each
changed row says so in its note, so it can be undone.

  python3 tools/relabel_clicks.py            list what would change, write nothing
  python3 tools/relabel_clicks.py --write    back up pings.csv, then change it
  python3 tools/relabel_clicks.py --undo --write    put those labels back

Stop the detector before --write: it keeps pings.csv open.
"""

import argparse
import csv
import glob
import os
import shutil
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
import echo_shape  # noqa: E402

MARK = "was PING, relabelled: too short to be an echo"


def read_curve(path):
    """Return (dB over floor per sample, ms per sample), or None."""
    try:
        with open(path, newline="") as f:
            rows = [(float(r["t_ms"]), float(r["db"]) - float(r["floor"]))
                    for r in csv.DictReader(f)]
    except (OSError, KeyError, TypeError, ValueError):
        return None
    if len(rows) < 5 or rows[-1][0] <= rows[0][0]:
        return None
    return [a for _, a in rows], (rows[-1][0] - rows[0][0]) / (len(rows) - 1)


def open_elsewhere(path):
    """Process ids that hold the file open (Linux; sees all only as root)."""
    pids = set()
    for fd in glob.glob("/proc/[0-9]*/fd/*"):
        try:
            if os.path.samefile(fd, path):
                pids.add(fd.split("/")[2])
        except OSError:
            pass
    return sorted(pids)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data-dir", default=os.path.join(REPO, "data"))
    ap.add_argument("--write", action="store_true", help="make the change")
    ap.add_argument("--undo", action="store_true",
                    help="put back the labels this tool changed")
    args = ap.parse_args()
    path = os.path.join(args.data_dir, "pings.csv")

    with open(path, newline="") as f:
        rows = list(csv.reader(f))
    head = list(rows[0])
    if head[-1] == "note":
        # logs begun before curves were saved keep their old heading, but newer
        # rows carry the curve's name in one more column
        head.append("curve_file")
    utc, kind, note, curve = (head.index(c) for c in
                              ("utc", "kind", "note", "curve_file"))
    pings = changed = no_curve = 0
    for r in rows[1:]:
        if len(r) != len(head):
            continue            # older or damaged row: leave it alone
        if args.undo:
            if r[kind] == "RF-IMPULSE" and r[note].endswith(MARK):
                r[kind] = "PING"
                r[note] = r[note][:-len(MARK)].rstrip("; ")
                changed += 1
                print(f"{r[utc]}  RF-IMPULSE -> PING")
            continue
        if r[kind] != "PING":
            continue
        pings += 1
        got = read_curve(os.path.join(args.data_dir, "ping_curves",
                                      os.path.basename(r[curve]))) if r[curve] else None
        if got is None:
            no_curve += 1
        elif echo_shape.is_click(*got):
            held = echo_shape.longest_hold_ms(*got)
            print(f"{r[utc]}  held {held:.0f} ms, peak +{max(got[0]):.1f} dB  "
                  "PING -> RF-IMPULSE")
            r[kind] = "RF-IMPULSE"
            r[note] = "; ".join(x for x in (r[note], MARK) if x)
            changed += 1

    if not args.undo:
        print(f"\n{pings} pings: {changed} are clicks, {pings - changed} stay PING "
              f"({no_curve} of those have no usable curve)")
    if not args.write:
        print(f"{changed} rows would change. Nothing was written (add --write).")
        return 0
    if not changed:
        print("Nothing to change.")
        return 0
    pids = open_elsewhere(path)
    if pids:
        print(f"STOPPED: pings.csv is open in process {', '.join(pids)}. Stop the "
              "detector first. Nothing was written.", file=sys.stderr)
        return 1
    backup = f"{path}.bak-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    shutil.copy2(path, backup)
    tmp = path + ".tmp"
    with open(tmp, "w", newline="") as f:
        csv.writer(f).writerows(rows)
        f.flush()
        os.fsync(f.fileno())
    shutil.copystat(path, tmp)
    owner = os.stat(path)
    os.chown(tmp, owner.st_uid, owner.st_gid)
    os.replace(tmp, path)
    print(f"{changed} rows changed. Backup: {backup}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
