/* Echoes-style charts for the Starfall Sentinel dashboard: waterfall in
   Echoes' own palette, S in red, N in cyan, S-N in orange, thresholds in
   yellow / green. No dependencies. curve_plot.py draws the same event chart
   as a PNG for Discord - keep the two in step. */
const Echoes = (() => {
  const COLORS = { S: '#ff0000', N: '#00ffff', diff: '#ff8c00',
    up: '#ffff00', down: '#00ff00',
    overlay: 'rgba(0,255,255,.35)', grid: '#303030', frame: '#696969', text: '#c3c2b7' };
  const PALETTE = [[0, 0, 0], [0, 0, 255], [128, 0, 128], [255, 165, 0],
    [255, 255, 0], [255, 255, 255]];
  const RANGE_DB = 40;   // colour scale: median (noise) = black, +40 dB = white
  const FONT = '11px ui-monospace, Menlo, Consolas, monospace';

  function decodeRow(b64) {
    const s = atob(b64), out = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  }

  function median(rows) {
    const hist = new Uint32Array(256);
    let total = 0;
    rows.forEach(r => { total += r.length; for (const v of r) hist[v]++; });
    for (let v = 0, acc = 0; v < 256; v++) {
      acc += hist[v];
      if (acc >= total / 2) return v;
    }
    return 0;
  }

  function lut(rows, dbStep) {
    const ref = median(rows), out = new Uint8Array(256 * 3);
    for (let v = 0; v < 256; v++) {
      const f = Math.min(1, Math.max(0, (v - ref) * dbStep / RANGE_DB)) * (PALETTE.length - 1);
      const i = Math.min(PALETTE.length - 2, Math.floor(f));
      for (let c = 0; c < 3; c++) {
        out[v * 3 + c] = PALETTE[i][c] + (PALETTE[i + 1][c] - PALETTE[i][c]) * (f - i);
      }
    }
    return out;
  }

  function ticks(lo, hi, target) {
    const raw = Math.max(1e-9, (hi - lo) / target);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 5, 10].map(m => m * mag).find(s => s >= raw);
    const out = [];
    for (let k = Math.ceil(lo / step - 1e-9); k * step <= hi + 1e-9; k++) {
      out.push(Number((k * step).toFixed(6)));
    }
    return out;
  }
  const signed = v => (v > 0 ? '+' : '') + v;

  // Canvas sized to its CSS box, in CSS pixels, sharp on any display.
  function begin(canvas) {
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const g = canvas.getContext('2d');
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = '#000';
    g.fillRect(0, 0, w, h);
    g.font = FONT;
    g.textBaseline = 'middle';
    return { g, w, h };
  }

  function text(g, s, x, y, align) {
    g.fillStyle = COLORS.text;
    g.textAlign = align;
    g.fillText(s, x, y);
  }

  function line(g, x0, y0, x1, y1, color) {
    g.strokeStyle = color;
    g.lineWidth = 1;
    g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y1); g.stroke();
  }

  // Echoes' dashed cyan grid over the waterfall
  function overlay(g, x0, y0, x1, y1) {
    g.setLineDash([3, 4]);
    line(g, x0, y0, x1, y1, COLORS.overlay);
    g.setLineDash([]);
  }

  // Spectra into box b, newest on top. tMs[i] is when rows[i] was taken;
  // a gap longer than maxGap ms (receiver stopped) stays black.
  function waterfall(g, b, meta, tMs, rows, t0, t1, maxGap) {
    const h = Math.max(1, Math.round(b.h)), n = meta.bins, colors = lut(rows, meta.db_step);
    const img = new ImageData(n, h);
    let k = rows.length - 1;
    for (let y = 0; y < h; y++) {
      const t = t1 - (y + 0.5) / h * (t1 - t0);
      while (k > 0 && tMs[k] > t) k--;
      const row = rows[k], blank = tMs[k] > t || t - tMs[k] > maxGap;
      for (let x = 0; x < n; x++) {
        const o = (y * n + x) * 4, v = blank ? 0 : row[x] * 3;
        img.data[o] = blank ? 0 : colors[v];
        img.data[o + 1] = blank ? 0 : colors[v + 1];
        img.data[o + 2] = blank ? 0 : colors[v + 2];
        img.data[o + 3] = 255;
      }
    }
    const off = document.createElement('canvas');
    off.width = n; off.height = h;
    off.getContext('2d').putImageData(img, 0, 0);
    g.imageSmoothingEnabled = false;
    g.drawImage(off, b.x, b.y, b.w, b.h);

    const left = meta.f0_hz - meta.df_hz / 2, span = n * meta.df_hz;
    ticks(left, left + span, Math.max(2, b.w / 70)).forEach(f => {
      const x = b.x + (f - left) / span * b.w;
      line(g, x, b.y + b.h, x, b.y + b.h + 4, COLORS.frame);
      overlay(g, x, b.y, x, b.y + b.h);
      if (x > b.x + 16 && x < b.x + b.w - 16) text(g, signed(f), x, b.y + b.h + 12, 'center');
    });
    text(g, 'Doppler [Hz]', b.x + b.w / 2, b.y + b.h + 27, 'center');
    g.strokeStyle = COLORS.frame;
    g.strokeRect(b.x, b.y, b.w, b.h);
  }

  // One event: waterfall beside the power profile on a shared time axis, or
  // the profile alone (time across) for events saved without a spectrum.
  function drawEvent(canvas, data) {
    const { g, w, h } = begin(canvas);
    const m = /_(\d+)\.csv$/.exec(data.file || '');
    const zero = m ? Number(m[1]) : data.t_ms[0];
    const t0 = data.t_ms[0], t1 = Math.max(data.t_ms[data.t_ms.length - 1], t0 + 1);
    const up = data.threshold_db, down = data.end_margin_db;
    const diff = data.db.map((d, i) => d - data.floor[i]);
    const lo = Math.min(0, ...diff) - 1, hi = Math.max(up, ...diff) + 1;
    const spec = data.spectrum, left = 50, top = 22, ph = h - top - 38;
    const secs = ticks((t0 - zero) / 1000, (t1 - zero) / 1000, Math.max(2, spec ? ph / 32 : w / 90));
    const yT = t => top + (t1 - t) / (t1 - t0) * ph;
    let p, at;
    if (spec) {
      const ww = Math.round((w - left) * 0.6);
      waterfall(g, { x: left, y: top, w: ww, h: ph }, spec, spec.t_ms,
        spec.rows.map(decodeRow), t0, t1, Infinity);
      p = { x: left + ww + 10, w: w - left - ww - 20 };
      const xD = d => p.x + (d - lo) / (hi - lo) * p.w;
      secs.forEach(s => {
        const y = yT(zero + s * 1000);
        line(g, left - 4, y, left, y, COLORS.frame);
        overlay(g, left, y, left + ww, y);
        line(g, p.x, y, p.x + p.w, y, COLORS.grid);
        text(g, signed(s) + 's', left - 6, y, 'right');
      });
      ticks(lo, hi, Math.max(2, p.w / 45)).forEach(d => {
        line(g, xD(d), top, xD(d), top + ph, COLORS.grid);
        text(g, String(d), xD(d), top + ph + 12, 'center');
      });
      text(g, 'S−N [dB]', p.x + p.w / 2, top + ph + 27, 'center');
      at = (t, d) => [xD(d), yT(t)];
    } else {
      p = { x: left, w: w - left - 12 };
      const xT = t => p.x + (t - t0) / (t1 - t0) * p.w;
      const yD = d => top + (hi - d) / (hi - lo) * ph;
      secs.forEach(s => {
        const x = xT(zero + s * 1000);
        line(g, x, top, x, top + ph, COLORS.grid);
        text(g, signed(s) + 's', x, top + ph + 12, 'center');
      });
      ticks(lo, hi, Math.max(2, ph / 28)).forEach(d => {
        line(g, p.x, yD(d), p.x + p.w, yD(d), COLORS.grid);
        text(g, String(d), p.x - 6, yD(d), 'right');
      });
      text(g, 'dB', p.x - 6, 10, 'right');
      text(g, 'time from trigger (no spectrum saved for this event)', p.x + p.w / 2, top + ph + 27, 'center');
      at = (t, d) => [xT(t), yD(d)];
    }
    const trace = (vals, color) => {
      g.strokeStyle = color; g.lineWidth = 1.5;
      g.beginPath();
      vals.forEach((d, i) => g.lineTo(...at(data.t_ms[i], d)));
      g.stroke();
    };
    trace(diff.map(() => down), COLORS.down);
    trace(diff.map(() => up), COLORS.up);
    trace(diff, COLORS.diff);
    g.strokeStyle = COLORS.frame; g.lineWidth = 1;
    g.strokeRect(p.x, top, p.w, ph);
    let x = p.x;
    const legend = words => [['S−N', COLORS.diff], [words[0] + '+' + up, COLORS.up],
      [words[1] + '+' + down, COLORS.down]];
    const wide = legend(['start ', 'end ']);
    const fits = wide.reduce((sum, [label]) => sum + 24 + g.measureText(label).width, 0) <= p.w + 10;
    (fits ? wide : legend(['', ''])).forEach(([label, color]) => {
      g.fillStyle = color; g.fillRect(x, 9, 10, 2);
      text(g, label, x + 14, 10, 'left');
      x += 24 + g.measureText(label).width;
    });
  }

  // Scrolling waterfall fed by /api/spectrum, newest line on top.
  class LiveWaterfall {
    constructor(canvas, tip, spanMs) {
      Object.assign(this, { canvas, tip, spanMs, meta: null, t: [], rows: [] });
      canvas.addEventListener('mousemove', e => this.hover(e));
      canvas.addEventListener('mouseleave', () => { tip.style.display = 'none'; });
    }
    async update() {
      const since = this.t.length ? this.t[this.t.length - 1] : 0;
      const d = await (await fetch('/api/spectrum?since=' + since)).json();
      if (!d.meta) return false;
      if (JSON.stringify(d.meta) !== JSON.stringify(this.meta)) {
        const stale = this.meta !== null;
        this.meta = d.meta; this.t = []; this.rows = [];
        if (stale) return this.update();   // detector restarted on a new scale
      }
      d.rows.forEach(([t, r]) => { this.t.push(t); this.rows.push(decodeRow(r)); });
      const cut = Date.now() - this.spanMs;
      let drop = 0;
      while (drop < this.t.length && this.t[drop] < cut) drop++;
      this.t.splice(0, drop); this.rows.splice(0, drop);
      this.draw();
      return this.rows.length > 0;
    }
    draw() {
      if (!this.meta || !this.canvas.clientWidth) return;
      const { g, w, h } = begin(this.canvas);
      this.t1 = Date.now(); this.t0 = this.t1 - this.spanMs;
      this.box = { x: 62, y: 8, w: w - 74, h: h - 46 };
      const b = this.box;
      if (this.rows.length) {
        waterfall(g, b, this.meta, this.t, this.rows, this.t0, this.t1, 5000);
      } else {
        text(g, 'no recent spectra', w / 2, h / 2, 'center');
      }
      for (let t = Math.ceil(this.t0 / 60000) * 60000; t <= this.t1; t += 60000) {
        const y = b.y + (this.t1 - t) / this.spanMs * b.h;
        line(g, b.x - 4, y, b.x, y, COLORS.frame);
        overlay(g, b.x, y, b.x + b.w, y);
        text(g, new Date(t).toISOString().slice(11, 16), b.x - 7, y, 'right');
      }
    }
    hover(e) {
      const b = this.box, x = e.offsetX, y = e.offsetY;
      if (!b || !this.rows.length || x < b.x || x >= b.x + b.w || y < b.y || y >= b.y + b.h) {
        this.tip.style.display = 'none'; return;
      }
      const t = this.t1 - (y - b.y) / b.h * this.spanMs;
      let k = this.t.length - 1;
      while (k > 0 && this.t[k] > t) k--;
      const bin = Math.floor((x - b.x) / b.w * this.meta.bins);
      const over = (this.rows[k][bin] - median(this.rows)) * this.meta.db_step;
      this.tip.style.display = 'block';
      this.tip.style.left = Math.min(x + 14, this.canvas.clientWidth - 230) + 'px';
      this.tip.style.top = (y + 12) + 'px';
      this.tip.textContent = new Date(this.t[k]).toISOString().slice(11, 19) + ' UTC · ' +
        signed(Math.round(this.meta.f0_hz + bin * this.meta.df_hz)) + ' Hz · ' +
        signed(Number(over.toFixed(1))) + ' dB vs noise';
    }
  }

  // uPlot axes in UTC, 24 h, like every other time on the station's pages
  const utc = ts => uPlot.tzDate(new Date(ts * 1000), 'Etc/UTC');
  const clock = (u, splits, axis, space, incr) => splits.map(t => {
    const iso = new Date(t * 1000).toISOString();
    if (incr >= 3600 && iso.slice(11, 16) === '00:00') return iso.slice(5, 10);
    return iso.slice(11, incr < 60 ? 19 : 16);
  });

  return { COLORS, utc, clock, drawEvent, LiveWaterfall };
})();
