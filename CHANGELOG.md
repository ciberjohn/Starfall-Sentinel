# Changelog

## Unreleased — Echoes-style charts

The charts now follow the look of Echoes, the meteor-scatter SDR software.

- **Live waterfall** on the dashboard: Doppler across, newest line on top,
  last 5 minutes, in Echoes' black-blue-purple-orange-yellow-white palette.
- **Power strips** below it: S (red) and N (cyan), then S−N (orange) with the
  start and end thresholds. Axes are UTC, 24 h.
- **Every event** (dashboard, `/ping-curves`, Discord PNG) shows its own
  waterfall beside its S−N profile and thresholds on one time axis. Events recorded before
  this version have no spectrum and show the power profile alone.
- **Receiver mode**: `rtl_fm` now runs as `-M raw` instead of `-M am`, because
  AM discards the frequency information a waterfall needs. The detector
  rebuilds the AM level with rtl_fm's own arithmetic, so thresholds, levels and
  detections are unchanged (`simulate.py --test-iq` checks this).
  `spectrum = false` restores the old mode.
- New files: `data/live_spectrum.*` and `data/ping_spectra/` (~15 KB per event,
  90 days). `backup.sh` picks them up with the rest of `data/`.
- **Self-update** (off by default): after `./deploy.sh --auto-update`, publishing
  a GitHub release deploys it to the station, with a health check and automatic
  return to the previous version. See the README.

Fixed along the way:

- `graves-archive.service` pointed at an old folder that `deploy.sh` did not
  rewrite, so the daily curve archive could not run.
- False pings: a click of interference below `impulse_db` was logged as PING
  and rated "likely meteor". An event that never holds above the floor for more
  than 20 ms is now RF-IMPULSE at any strength, so it raises no alert and is not
  counted. Rows already in `pings.csv` keep their old label until relabelled.
- `tools/relabel_clicks.py` applies the click rule to older rows that still have
  a saved curve. It lists first, backs up before writing, and can be undone.
- The IMO report counted RF-IMPULSE clicks as meteor echoes. It now counts PING
  only and states how many clicks it left out.
- The IMO report's SSH option had one machine's name built in. It is now
  `--pull-from-station`, set with `STARFALL_HOST` and `STARFALL_PINGS`, and it
  stops instead of reporting 0 echoes if it cannot get the log.
- The chart legend no longer runs off narrow cards on `/ping-curves`.
- Discord alerts had lost their chart since v2.0.0: `curve_plot.py` still
  imported the deleted `sstv_decoder.py`.
- The hourly chart on `/sporadic-e` was always empty (it read the wrong field).

## v2.0.1 — 2026-10-21 — Dashboard script fix

Removing the ISS loader left one stray closing brace in the dashboard's inline
JavaScript. The whole `<script>` block failed to parse, so everything after it
stopped running: the event table stayed empty, the live chart frozen, and only
the server-rendered markup appeared. The data was never missing — `/api/pings`
served the full history throughout.

Fixed the brace, and added a deploy check that parses the rendered page's inline
script before a dashboard change is called done.

## v2.0.0 — 2026-10-21 — Meteor only

**The station stops listening to the ISS. It keeps predicting it.**

### What changed

- Removed the ISS receive path: `iss_scheduler.py`, `iss_recorder.py`,
  `iss_sstv_decode.py`, `sstv_decoder.py`, the `graves-iss*` and `iss-sstv*`
  units and timers, the clip-retention tiers, and the `/api/iss-*`, `/iss-clips`,
  `/api/sstv`, `/sstv-images` and `/iss-sstv` endpoints.
- Removed the ISS audio log and the SSTV gallery from the dashboard.
- Added `/api/iss-upcoming` and an **ISS Passes** table: the next eight passes
  over 72 hours above 10°, from the TLE, touching no radio.
- Removed the `[iss]`, `[sstv]` and ISS parts of `[retention]` from
  `config.ini.example`.
- `satpass.fetch_tle()` now walks a source chain — Celestrak, then
  wheretheiss.at, then tle.ivanstanojevic.me — before falling back to a stale
  disk cache. Celestrak returned HTTP 500 and timed out from this estate during
  the migration, which would otherwise have emptied the pass table silently.

### Why

The ISS subsystem had run 40 passes since 5 August: 200 hits, 435 decode rows,
327 spectrogram BMPs, and **zero SSTV images**. What it did produce was 219 MB
of mostly-noise clips and a decode pipeline to maintain.

The obvious argument — that retuning the dongle costs meteor coverage — turns
out to be small: 33.4 minutes across eleven weeks. That is not why this change
was made, and it would be dishonest to sell it that way. The change is about
maintenance cost: a second receiver mode, three decoders, a retention policy and
a gallery, all in service of an output that never once appeared.

One dongle, one owner. With the ISS path gone the receiver never leaves
143.050 MHz, which is also the simplest possible failure surface for a station
that is meant to run unattended.

### What you keep

- Meteor detection at 143.050 MHz, uninterrupted, with the same alerts,
  ping curves, sporadic-E log and IMO report.
- ISS pass predictions on the dashboard — useful for pointing a hand-held or a
  second receiver, which is what the passes were ever actually good for here.
- All historical CSVs (`iss_passes.csv`, `iss_hits.csv`, `iss_events.csv`,
  `iss_decodes.csv`) are untouched. Only the audio/bitmap clips were deleted,
  at the owner's explicit instruction.

### Upgrading

Existing installs should disable the retired units before updating:

```bash
systemctl --user disable --now graves-iss.service \
  graves-iss-decoder.timer graves-iss-retention.timer iss-sstv.timer
```

`deploy.sh` no longer installs them. Any `[iss]`, `[sstv]` or ISS retention keys
left in an existing `config.ini` are ignored and can be deleted.
