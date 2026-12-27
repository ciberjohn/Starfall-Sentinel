#!/usr/bin/env python3
"""Check imo_report.py's SSH option with a stand-in ssh. Standard library only."""

import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = """utc,local,start_ms,duration_ms,peak_db_over_floor,peak_level_db,floor_db,kind,note
2026-12-26T03:10:00.000Z,x,0,900,9.0,55.0,46.0,PING,,a.csv
2026-12-26T03:20:00.000Z,x,0,50,9.0,55.0,46.0,RF-IMPULSE,,b.csv
2026-12-26T04:00:00.000Z,x,0,9000,9.0,55.0,46.0,LONG,,c.csv
2026-12-25T03:00:00.000Z,x,0,900,9.0,55.0,46.0,PING,,d.csv
"""


def report(tmp, ssh_body, option):
    """Run the report with a fake ssh; return the result and the ssh arguments."""
    ssh, seen = os.path.join(tmp, "ssh"), os.path.join(tmp, "seen")
    with open(ssh, "w") as f:
        f.write(f'#!/bin/sh\necho "$@" > "{seen}"\n{ssh_body}\n')
    os.chmod(ssh, 0o755)
    env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"])
    env.pop("STARFALL_HOST", None)
    env.pop("STARFALL_PINGS", None)
    got = subprocess.run([sys.executable, os.path.join(REPO, "imo_report.py"), "--config",
                          os.path.join(tmp, "none.ini"), "--date", "2026-12-26", option],
                         capture_output=True, text=True, env=env)
    return got, open(seen).read()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        log = os.path.join(tmp, "log.csv")
        with open(log, "w") as f:
            f.write(LOG)
        got, seen = report(tmp, f'cat "{log}"', "--pull-from-station")
        assert got.returncode == 0, got.stderr
        assert seen.split()[-3:] == ["my-station", "cat", "~/graves-detector/data/pings.csv"], seen
        assert "Total PING echoes: 1 " in got.stdout and "03:00      1" in got.stdout, got.stdout
        for broken in ("exit 255", "exit 0", "echo hello", f'cat "{log}"; exit 1'):
            got, _ = report(tmp, broken, "--pull-from-station")
            assert got.returncode != 0 and "Total PING" not in got.stdout, broken
    print("PASS: IMO report test")


if __name__ == "__main__":
    main()
