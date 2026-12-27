#!/usr/bin/env python3
"""Check tools/relabel_clicks.py on a small log. Standard library only."""

import csv
import glob
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEAD = ["utc", "local", "start_ms", "duration_ms", "peak_db_over_floor",
        "peak_level_db", "floor_db", "kind", "note", "curve_file"]


def run(data, *args):
    return subprocess.run([sys.executable, os.path.join(REPO, "tools", "relabel_clicks.py"),
                           "--data-dir", data, *args], capture_output=True, text=True)


def check(head):
    # name, kind, raised samples, ms per sample (None = no curve), kind wanted
    cases = [("click10", "PING", 1, 10, "RF-IMPULSE"), ("click20", "PING", 2, 10, "RF-IMPULSE"),
             ("brief40", "PING", 4, 10, "PING"), ("echo250", "PING", 25, 10, "PING"),
             ("slow50", "PING", 1, 50, "PING"), ("nocurve", "PING", 1, None, "PING"),
             ("long", "LONG", 1, 10, "LONG"), ("impulse", "RF-IMPULSE", 1, 10, "RF-IMPULSE")]
    with tempfile.TemporaryDirectory() as data:
        os.mkdir(os.path.join(data, "ping_curves"))
        path = os.path.join(data, "pings.csv")
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(head)
            for name, kind, raised, ms, _ in cases:
                w.writerow([name, "", 0, 50, 9, 55, 46, kind, "", name + ".csv"])
                if ms:
                    with open(os.path.join(data, "ping_curves", name + ".csv"), "w") as c:
                        c.write("t_ms,db,floor\n" + "".join(
                            f"{i * ms},{56 if 50 <= i < 50 + raised else 46}.00,46.00\n"
                            for i in range(100)))
        os.chmod(path, 0o640)
        before = open(path, "rb").read()

        assert "2 rows would change" in run(data).stdout
        assert open(path, "rb").read() == before, "a dry run wrote something"
        with open(path, "a"):
            assert run(data, "--write").returncode == 1, "wrote while the log was open"
        assert open(path, "rb").read() == before

        out = run(data, "--write")
        assert out.returncode == 0, out.stderr
        rows = list(csv.reader(open(path, newline="")))
        assert rows[0] == head, "heading changed"
        kinds = [r[HEAD.index("kind")] for r in rows[1:]]
        assert kinds == [c[4] for c in cases], kinds
        assert os.stat(path).st_mode & 0o777 == 0o640, "file mode changed"
        backup, = glob.glob(path + ".bak-*")
        assert open(backup, "rb").read() == before, "bad backup"
        assert "Nothing to change" in run(data, "--write").stdout

        sys.path.insert(0, REPO)
        import imo_report
        log = open(path).read().replace("click", "2026-12-27T01:click")
        log = log.replace("brief40,", "2026-12-27T01:brief40,", 1)
        report = imo_report.build_report(log, "2026-12-27", {}, "x", "x")
        assert "Total PING echoes: 1 " in report and "clicks excluded: 2" in report, report

        run(data, "--undo", "--write")
        assert open(path, "rb").read() == before, "undo did not restore the log"


def main():
    check(HEAD)
    check(HEAD[:-1])    # a log begun before curves were saved
    print("PASS: relabel test")


if __name__ == "__main__":
    main()
