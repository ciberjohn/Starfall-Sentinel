#!/usr/bin/env python3
"""Open every dashboard page in headless Chromium; fail on any JavaScript error.

Needs Playwright (CI only; the station itself needs no pip packages):
  pip install playwright && playwright install chromium
  python3 tests/check_dashboard.py

The NOAA and TLE lookups are allowed to fail: only script errors and missing
simulated data count, never an unavailable outside service.
"""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

from make_station_data import REPO, make

# True once something other than one flat colour has been drawn on the canvas
DRAWN = """sel => { const c = document.querySelector(sel);
  if (!c || !c.width || !c.height) return false;
  const p = new Uint32Array(c.getContext('2d')
    .getImageData(0, 0, c.width, c.height).data.buffer);
  return p.some(v => v !== p[0]); }"""


def check_main(page):
    page.wait_for_selector("#chart canvas")
    button = page.locator(".curve-btn").first
    button.wait_for()
    button.click()
    # the table is rebuilt every 5 s, which closes the row: poll quickly
    page.wait_for_function(DRAWN, arg=".curve-row canvas", polling=50)


def check_curves(page):
    page.wait_for_function(DRAWN, arg=".card canvas")


def check_sporadic(page):
    page.wait_for_selector("#chart canvas")
    page.wait_for_selector("#events tbody td.num")


PAGES = (("/", check_main), ("/ping-curves", check_curves),
         ("/sporadic-e", check_sporadic))


def wait_until_up(server, url):
    for _ in range(100):
        if server.poll() is not None:
            sys.exit("FAIL: dashboard.py exited at start-up")
        try:
            urllib.request.urlopen(url, timeout=2).close()
            return
        except OSError:
            time.sleep(0.1)
    sys.exit("FAIL: dashboard.py did not start")


def main():
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        data = os.path.join(tmp, "data")
        make(data)
        config = os.path.join(tmp, "config.ini")
        shutil.copy(os.path.join(REPO, "config.ini.example"), config)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [sys.executable, os.path.join(REPO, "dashboard.py"), "--host", "127.0.0.1",
             "--port", str(port), "--data-dir", data, "--config", config])
        try:
            wait_until_up(server, base + "/status")
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                for path, check in PAGES:
                    errors = []
                    page = browser.new_page()
                    page.set_default_timeout(15000)
                    # uncaught exceptions, syntax errors, unhandled rejections
                    page.on("pageerror", lambda e, errs=errors: errs.append(str(e)))
                    page.goto(base + path, wait_until="load")
                    try:
                        check(page)
                    except Exception as exc:
                        errors.append(f"expected content missing: {exc}")
                    page.wait_for_timeout(3000)  # let the refresh timers run
                    page.close()
                    print(f"{'FAIL' if errors else 'PASS'}: {path}")
                    failures += [f"{path}: {e}" for e in errors]
                browser.close()
        finally:
            server.terminate()
            server.wait()
    for f in failures:
        print("  " + f)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
