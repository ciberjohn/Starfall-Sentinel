#!/usr/bin/env python3
"""Synthetic GRAVES audio generator + end-to-end detector test.

Generates Gaussian noise with injected meteor-ping bursts (fast rise,
exponential decay, random SNR/duration) plus one LONG interference event,
then verifies the detector reports exactly what was injected.

Usage:
  python3 simulate.py --out /tmp/test.pcm     # write raw 16-bit LE PCM
  python3 simulate.py --test                  # pipe into detector.py and verify
  python3 simulate.py --test-iq               # Doppler / waterfall path
  python3 simulate.py --out-iq /tmp/test.iq   # raw I/Q, for --stdin-format iq
"""

import argparse
import array
import base64
import csv
import math
import os
import random
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def gen_audio(cfg):
    rate = cfg["sample_rate"]
    total = int(rate * cfg["duration"])
    sigma = cfg["noise_sigma"]
    rng = random.Random(cfg["seed"])
    samples = [rng.gauss(0.0, sigma) for _ in range(total)]

    events = []  # injected ground truth

    # meteor pings - sequential placement, never overlapping in time
    max_dur = cfg["max_ms"] / 1000.0
    gap = max_dur + 0.6  # min gap between END of one ping and start of next
    n = cfg["n_pings"]
    s0 = rng.uniform(1.0, max(2.0, 15.0 - (n - 1) * gap))
    starts = [s0]
    for _ in range(n - 1):
        starts.append(starts[-1] + rng.uniform(gap, gap + 0.4))
    for start in starts:
        dur = rng.uniform(cfg["min_ms"], cfg["max_ms"]) / 1000.0
        snr_db = rng.uniform(cfg["snr_min"], cfg["snr_max"])
        amp = sigma * (10.0 ** (snr_db / 20.0))
        events.append({"kind": "PING", "start": start, "dur": dur,
                       "snr_db": snr_db})
        s0 = int(start * rate)
        n = int(dur * rate)
        rise = max(1, int(0.02 * rate))
        for j in range(n):
            if j < rise:
                env = j / rise
            else:
                env = math.exp(-(j - rise) / rate / (dur * 0.5))
            idx = s0 + j
            if idx < total:
                samples[idx] += amp * env * rng.gauss(0.0, 1.0)

    # one LONG interference event (e.g. sporadic-E / aircraft scatter)
    long_dur = cfg["long_dur"]
    last_ping_end = starts[-1] + max_dur + 1.0
    start = rng.uniform(max(16.0, last_ping_end),
                        max(17.0, cfg["duration"] - long_dur - 1.0))
    amp = sigma * (10.0 ** (cfg["long_snr_db"] / 20.0))
    events.append({"kind": "LONG", "start": start, "dur": long_dur,
                   "snr_db": cfg["long_snr_db"]})
    s0 = int(start * rate)
    n = int(long_dur * rate)
    for j in range(n):
        idx = s0 + j
        if idx < total:
            samples[idx] += amp * rng.gauss(0.0, 1.0)

    return samples, events


def to_pcm(samples):
    a = array.array("h")
    for s in samples:
        v = int(round(s))
        if v > 32767:
            v = 32767
        elif v < -32768:
            v = -32768
        a.append(v)
    return a.tobytes()


def gen_iq(cfg):
    """I/Q as rtl_fm -M raw delivers it: noise plus Doppler-shifted echoes.
    Each ping is a fast-sliding head echo that settles into a decaying trail;
    the LONG event is an aircraft drifting slowly through zero Doppler."""
    rate = cfg["sample_rate"]
    total = int(rate * cfg["duration"])
    rng = random.Random(cfg["seed"])
    # rtl_fm raw samples are small integers (AM output is these x am_scale)
    sigma = cfg["noise_sigma"] / 12.0
    si = [rng.gauss(0.0, sigma) for _ in range(total)]
    sq = [rng.gauss(0.0, sigma) for _ in range(total)]
    events = []

    def add(start, dur, snr_db, freq_at, env_at):
        amp = sigma * math.sqrt(2) * 10.0 ** (snr_db / 20.0)
        phase = 0.0
        s0 = int(start * rate)
        for j in range(min(int(dur * rate), total - s0)):
            t = j / rate
            phase += 2 * math.pi * freq_at(t) / rate
            a = amp * env_at(t)
            si[s0 + j] += a * math.cos(phase)
            sq[s0 + j] += a * math.sin(phase)

    n = cfg["n_pings"]
    slot = (cfg["duration"] - cfg["long_dur"] - 5.0) / n
    for k in range(n):
        dur = rng.uniform(0.4, max(0.5, min(cfg["max_ms"] / 1000.0, slot - 1.5)))
        start = 2.0 + k * slot
        snr = rng.uniform(cfg["snr_min"], cfg["snr_max"])
        trail = rng.uniform(-150.0, 150.0)
        head = rng.choice([-1, 1]) * rng.uniform(900.0, 2200.0)
        add(start, dur, snr,
            lambda t, tr=trail, h=head: tr + h * math.exp(-t / 0.06),
            lambda t, d=dur: min(1.0, t / 0.02) * math.exp(-t / (d * 0.5)))
        events.append({"kind": "PING", "start": start, "dur": dur,
                       "snr_db": snr, "trail_hz": trail})
    start = cfg["duration"] - cfg["long_dur"] - 2.0
    add(start, cfg["long_dur"], cfg["long_snr_db"],
        lambda t: 400.0 - 800.0 * t / cfg["long_dur"], lambda t: 1.0)
    events.append({"kind": "LONG", "start": start, "dur": cfg["long_dur"],
                   "snr_db": cfg["long_snr_db"]})
    out = [0.0] * (2 * total)
    out[0::2], out[1::2] = si, sq
    return out, events


def run_iq_test(cfg):
    """Check the I/Q path: it must log exactly what the AM path logs for the
    same signal, and each event spectrum must peak at the injected Doppler."""
    import spectrum
    iq, events = gen_iq(cfg)
    iq_pcm = to_pcm(iq)
    ints = array.array("h", iq_pcm)
    am = spectrum.magnitude(ints[0::2], ints[1::2],
                            spectrum.am_scale(cfg["sample_rate"]))
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        logs = {}
        for fmt, data in (("pcm", to_pcm(am)), ("iq", iq_pcm)):
            log = os.path.join(tmp, fmt, "pings.csv")
            proc = subprocess.run(
                [sys.executable, os.path.join(HERE, "detector.py"),
                 "--source", "stdin", "--stdin-format", fmt, "--log", log,
                 "--sample-rate", str(cfg["sample_rate"])],
                input=data, capture_output=True, timeout=300)
            if proc.returncode != 0:
                print("DETECTOR FAILED:", proc.stderr.decode(errors="replace"))
                return False
            logs[fmt] = parse_csv(log)
        cols = ("start_ms", "duration_ms", "peak_db_over_floor",
                "peak_level_db", "floor_db", "kind")
        rows = {f: [tuple(r[c] for c in cols) for r in logs[f]] for f in logs}
        if rows["pcm"] != rows["iq"]:
            print(f"FAIL: AM and I/Q logs differ\n AM {rows['pcm']}\n IQ {rows['iq']}")
            ok = False
        if [r["kind"] for r in logs["iq"]] != [e["kind"] for e in events]:
            print(f"FAIL: expected {[e['kind'] for e in events]}, "
                  f"got {[r['kind'] for r in logs['iq']]}")
            return False
        for r, e in zip(logs["iq"], events):
            doc = spectrum.load_event(os.path.join(tmp, "iq", "ping_spectra"),
                                      r["curve_file"])
            if doc is None:
                print(f"FAIL: no spectrum for {r['curve_file']}")
                ok = False
                continue
            if e["kind"] != "PING":
                continue
            # 0.25 s in, the head echo has gone and only the trail is left
            want_t = int(r["start_ms"]) + 250
            k = min(range(len(doc["t_ms"])), key=lambda i: abs(doc["t_ms"][i] - want_t))
            row = base64.b64decode(doc["rows"][k])
            got = doc["f0_hz"] + max(range(len(row)), key=row.__getitem__) * doc["df_hz"]
            good = abs(got - e["trail_hz"]) <= 2 * doc["df_hz"]
            print(f"{'ok  ' if good else 'FAIL'} ping at {e['start']:.1f} s: "
                  f"trail {e['trail_hz']:+.0f} Hz, spectrum peak {got:+.0f} Hz")
            ok = ok and good
    print(f"{'PASS' if ok else 'FAIL'}: I/Q detection and Doppler test")
    return ok


def run_click_test(cfg):
    """Clicks must be logged as RF-IMPULSE and brief or weak echoes as PING,
    with a trigger low enough to let the clicks in."""
    rate, sigma = cfg["sample_rate"], cfg["noise_sigma"]
    rng = random.Random(cfg["seed"])
    # (expected kind, [(start s, duration s, dB over noise)])
    cases = [
        ("RF-IMPULSE", [(3.012, 0.010, 11.0)]),
        ("RF-IMPULSE", [(6.005, 0.010, 13.0)]),            # straddles samples
        ("RF-IMPULSE", [(9.010, 0.010, 16.0)]),
        ("RF-IMPULSE", [(12.010, 0.010, 13.0), (12.130, 0.010, 13.0)]),
        ("PING", [(15.0, 0.060, 14.0)]),                   # brief echo
        ("PING", [(18.0, 0.400, 5.0)]),                    # weak echo
    ]
    samples = [rng.gauss(0.0, sigma) for _ in range(21 * rate)]
    for _, bursts in cases:
        for start, dur, db in bursts:
            gain = 10.0 ** (db / 20.0)
            for i in range(int(start * rate), int((start + dur) * rate)):
                samples[i] *= gain
    with tempfile.TemporaryDirectory() as tmp:
        log = os.path.join(tmp, "pings.csv")
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "detector.py"),
             "--source", "stdin", "--log", log, "--sample-rate", str(rate),
             "--threshold-db", "4", "--min-ms", "50"],
            input=to_pcm(samples), capture_output=True, timeout=120)
        if proc.returncode != 0:
            print("DETECTOR FAILED:", proc.stderr.decode(errors="replace"))
            return False
        got = [(r["kind"], int(r["start_ms"])) for r in parse_csv(log)]
    want = [kind for kind, _ in cases]
    ok = [k for k, _ in got] == want
    if not ok:
        print(f"expected {want}\ngot      {got}")
    print(f"{'PASS' if ok else 'FAIL'}: click versus echo test")
    return ok


def parse_csv(path):
    rows = []
    with open(path, newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            rows.append(row)
    return rows


def run_test(cfg):
    samples, events = gen_audio(cfg)
    events = sorted(events, key=lambda e: e["start"])  # chronological
    pcm = to_pcm(samples)
    print(f"[simulate] generated {cfg['duration']} s of {cfg['sample_rate']} Hz "
          f"audio: {cfg['n_pings']} pings + 1 LONG, seed {cfg['seed']}")

    with tempfile.TemporaryDirectory() as tmp:
        csv_path = os.path.join(tmp, "pings.csv")
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "detector.py"),
             "--source", "stdin",
             "--log", csv_path,
             "--window-ms", str(cfg["window_ms"]),
             "--threshold-db", str(cfg["threshold_db"]),
             "--min-ms", str(cfg["detector_min_ms"]),
             "--max-ms", str(cfg["detector_max_ms"]),
             "--sample-rate", str(cfg["sample_rate"])],
            input=pcm, capture_output=True, timeout=120)
        if proc.returncode != 0:
            print("DETECTOR FAILED:", proc.stderr.decode(errors="replace"))
            return False
        rows = parse_csv(csv_path)
    rows = sorted(rows, key=lambda r: int(r["start_ms"]))

    pings = [r for r in rows if r["kind"] == "PING"]
    longs = [r for r in rows if r["kind"] == "LONG"]
    exp_pings = [e for e in events if e["kind"] == "PING"]
    exp_longs = [e for e in events if e["kind"] == "LONG"]

    ok = True
    print(f"\nDetected: {len(pings)} PING rows, {len(longs)} LONG rows\n")
    print(f"{'detected':>10} {'start_ms':>10} {'dur_ms':>8} {'+dB':>7}  truth(start,dur,snr)")
    for i, r in enumerate(rows):
        e = events[i] if i < len(events) else None
        t = (f"({e['start']:.1f}s,{e['dur']*1000:.0f}ms,{e['snr_db']:.0f}dB)"
             if e else "?")
        print(f"{r['kind']:>10} {r['start_ms']:>10} {r['duration_ms']:>8} "
              f"{r['peak_db_over_floor']:>7}  {t}")

    # assertions
    if len(pings) != len(exp_pings):
        print(f"\nFAIL: expected {len(exp_pings)} PING rows, got {len(pings)}")
        ok = False
    for i, e in enumerate(exp_pings):
        if i < len(pings):
            d = float(pings[i]["duration_ms"])
            if not (0.3 * e["dur"] * 1000 <= d <= 1.3 * e["dur"] * 1000):
                print(f"FAIL: ping #{i} duration {d:.0f} ms outside "
                      f"tolerance of truth {e['dur']*1000:.0f} ms")
                ok = False
        else:
            ok = False
    if len(longs) != len(exp_longs):
        print(f"FAIL: expected {len(exp_longs)} LONG rows, got {len(longs)}")
        ok = False
    for i, e in enumerate(exp_longs):
        if i < len(longs):
            d = float(longs[i]["duration_ms"])
            if not (0.8 * e["dur"] * 1000 <= d <= 1.2 * e["dur"] * 1000):
                print(f"FAIL: long event duration {d:.0f} ms outside tolerance "
                      f"of truth {e['dur']*1000:.0f} ms")
                ok = False
        else:
            ok = False

    # false positives: any row not attributable (window edge effects only)
    if len(rows) > len(exp_pings) + len(exp_longs):
        extra = len(rows) - len(exp_pings) - len(exp_longs)
        print(f"WARN: {extra} extra rows (may be window-edge splits)")
    print(f"\n{'PASS' if ok else 'FAIL'}: end-to-end detector test")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=None, help="write raw PCM to file")
    ap.add_argument("--test", action="store_true", help="run detector test")
    ap.add_argument("--out-iq", default=None, help="write raw I/Q to file")
    ap.add_argument("--test-iq", action="store_true", help="run I/Q + Doppler test")
    ap.add_argument("--duration", type=float, default=40.0)
    ap.add_argument("--sample-rate", type=int, default=48000)
    ap.add_argument("--n-pings", type=int, default=6)
    ap.add_argument("--min-ms", type=float, default=250.0)
    ap.add_argument("--max-ms", type=float, default=2500.0)
    ap.add_argument("--snr-min", type=float, default=16.0)
    ap.add_argument("--snr-max", type=float, default=24.0)
    ap.add_argument("--long-snr-db", type=float, default=18.0)
    ap.add_argument("--long-dur", type=float, default=10.0)
    ap.add_argument("--detector-max-ms", type=float, default=8000.0,
                    help="detector LONG threshold (independent of ping max-ms)")
    ap.add_argument("--detector-min-ms", type=float, default=80.0,
                    help="detector minimum event duration")
    ap.add_argument("--noise-sigma", type=float, default=200.0)
    ap.add_argument("--threshold-db", type=float, default=10.0)
    ap.add_argument("--window-ms", type=float, default=50.0)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    cfg = vars(args)
    if cfg["out"]:
        samples, events = gen_audio(cfg)
        with open(cfg["out"], "wb") as f:
            f.write(to_pcm(samples))
        print(f"wrote {cfg['out']} ({cfg['duration']} s raw 16-bit LE PCM)")
        return 0
    if cfg["out_iq"]:
        samples, _ = gen_iq(cfg)
        with open(cfg["out_iq"], "wb") as f:
            f.write(to_pcm(samples))
        print(f"wrote {cfg['out_iq']} ({cfg['duration']} s raw 16-bit LE I/Q)")
        return 0
    if cfg["test_iq"]:
        return 0 if run_iq_test(cfg) else 1
    if cfg["test"]:
        ok = run_test(cfg)
        return 0 if run_click_test(cfg) and ok else 1
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
