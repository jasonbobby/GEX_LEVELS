// Indicator math for the GEX Levels chart. Pure functions: arrays in, arrays out.
// Every output has one value per input bar (null while the indicator warms up),
// so they line up with the candles bar-for-bar.
"use strict";
(function (root) {
  const isNum = (v) => v != null && isFinite(v);

  function sma(xs, n) {
    const out = new Array(xs.length).fill(null); let s = 0, cnt = 0;
    for (let i = 0; i < xs.length; i++) {
      s += xs[i]; cnt++;
      if (cnt > n) { s -= xs[i - n]; cnt = n; }
      if (cnt === n) out[i] = s / n;
    }
    return out;
  }
  // EMA seeded with the SMA of the first n values (same as thinkorswim / TradingView)
  function ema(xs, n) {
    const out = new Array(xs.length).fill(null), k = 2 / (n + 1);
    let start = xs.findIndex(isNum); if (start < 0) return out;
    if (xs.length - start < n) return out;
    let s = 0; for (let i = start; i < start + n; i++) s += xs[i];
    let e = s / n; out[start + n - 1] = e;
    for (let i = start + n; i < xs.length; i++) { e = xs[i] * k + e * (1 - k); out[i] = e; }
    return out;
  }
  // Wilder smoothing (RSI / ATR): first value = SMA of n, then (prev*(n-1) + x) / n
  function wilder(xs, n, start = 0) {
    const out = new Array(xs.length).fill(null);
    if (xs.length - start < n) return out;
    let s = 0; for (let i = start; i < start + n; i++) s += xs[i];
    let w = s / n; out[start + n - 1] = w;
    for (let i = start + n; i < xs.length; i++) { w = (w * (n - 1) + xs[i]) / n; out[i] = w; }
    return out;
  }
  // population standard deviation over n bars (thinkorswim's StDev)
  function stdev(xs, n) {
    const out = new Array(xs.length).fill(null), m = sma(xs, n);
    for (let i = n - 1; i < xs.length; i++) {
      let s = 0; for (let j = i - n + 1; j <= i; j++) s += (xs[j] - m[i]) ** 2;
      out[i] = Math.sqrt(s / n);
    }
    return out;
  }
  function bollinger(close, n = 20, mult = 2) {
    const mid = sma(close, n), sd = stdev(close, n);
    return { mid, upper: mid.map((m, i) => (m == null ? null : m + mult * sd[i])), lower: mid.map((m, i) => (m == null ? null : m - mult * sd[i])) };
  }
  function trueRange(bars) {
    return bars.map((b, i) => (i === 0 ? b.high - b.low
      : Math.max(b.high - b.low, Math.abs(b.high - bars[i - 1].close), Math.abs(b.low - bars[i - 1].close))));
  }
  function atr(bars, n = 14) { return wilder(trueRange(bars), n); }
  // thinkorswim KeltnerChannels defaults: simple average of price, shift = factor x simple average of true range
  function keltner(bars, n = 20, mult = 1.5) {
    const close = bars.map((b) => b.close), mid = sma(close, n), a = sma(trueRange(bars), n);
    return { mid, upper: mid.map((m, i) => (m == null || a[i] == null ? null : m + mult * a[i])),
      lower: mid.map((m, i) => (m == null || a[i] == null ? null : m - mult * a[i])) };
  }
  function rsi(close, n = 14) {
    const out = new Array(close.length).fill(null);
    if (close.length <= n) return out;
    const up = [0], dn = [0];
    for (let i = 1; i < close.length; i++) { const d = close[i] - close[i - 1]; up.push(Math.max(d, 0)); dn.push(Math.max(-d, 0)); }
    const au = wilder(up, n, 1), ad = wilder(dn, n, 1);
    for (let i = n; i < close.length; i++) {
      if (au[i] == null) continue;
      out[i] = ad[i] === 0 ? 100 : 100 - 100 / (1 + au[i] / ad[i]);
    }
    return out;
  }
  function macd(close, fast = 12, slow = 26, sig = 9) {
    const f = ema(close, fast), s = ema(close, slow);
    const line = f.map((v, i) => (v == null || s[i] == null ? null : v - s[i]));
    const first = line.findIndex(isNum);
    const signal = new Array(close.length).fill(null);
    if (first >= 0) { const e = ema(line.slice(first), sig); e.forEach((v, i) => { signal[first + i] = v; }); }
    return { line, signal, hist: line.map((v, i) => (v == null || signal[i] == null ? null : v - signal[i])) };
  }
  // least-squares line value at the last point of each n-bar window
  function linreg(xs, n) {
    const out = new Array(xs.length).fill(null);
    const sx = (n * (n - 1)) / 2, sxx = ((n - 1) * n * (2 * n - 1)) / 6, den = n * sxx - sx * sx;
    for (let i = n - 1; i < xs.length; i++) {
      let sy = 0, sxy = 0, ok = true;
      for (let j = 0; j < n; j++) { const y = xs[i - n + 1 + j]; if (!isNum(y)) { ok = false; break; } sy += y; sxy += j * y; }
      if (!ok) continue;
      const b = (n * sxy - sx * sy) / den, a = (sy - b * sx) / n;
      out[i] = a + b * (n - 1);
    }
    return out;
  }
  // TTM-style squeeze: "on" when the Bollinger Bands sit inside the Keltner Channels.
  // Momentum = linear regression of close minus the midpoint of (Donchian mid, SMA).
  function squeeze(bars, n = 20, bbMult = 2, kcMult = 1.5) {
    const close = bars.map((b) => b.close), bb = bollinger(close, n, bbMult);
    const mid = sma(close, n), a = sma(trueRange(bars), n);
    const on = bars.map((_, i) => (bb.upper[i] == null || a[i] == null ? null
      : bb.upper[i] < mid[i] + kcMult * a[i] && bb.lower[i] > mid[i] - kcMult * a[i]));
    const delta = bars.map((b, i) => {
      if (i < n - 1 || mid[i] == null) return null;
      let hh = -Infinity, ll = Infinity;
      for (let j = i - n + 1; j <= i; j++) { hh = Math.max(hh, bars[j].high); ll = Math.min(ll, bars[j].low); }
      return close[i] - ((hh + ll) / 2 + mid[i]) / 2;
    });
    return { on, mom: linreg(delta, n) };
  }
  // session VWAP with standard-deviation bands; `isNewSession(i)` marks the first bar of each session,
  // `skip(i)` excludes bars (pre/post market)
  function vwapBands(bars, isNewSession, skip) {
    const v = [], sd = []; let pv = 0, pv2 = 0, vv = 0;
    bars.forEach((b, i) => {
      if (skip(i)) { v.push(null); sd.push(null); return; }
      if (isNewSession(i)) { pv = 0; pv2 = 0; vv = 0; }
      const tp = (b.high + b.low + b.close) / 3, vol = b.volume || 0;
      pv += tp * vol; pv2 += tp * tp * vol; vv += vol;
      if (vv > 0) { const m = pv / vv; v.push(m); sd.push(Math.sqrt(Math.max(pv2 / vv - m * m, 0))); }
      else { v.push(null); sd.push(null); }
    });
    return { vwap: v, sd };
  }
  // opening range: high/low of the first `minutes` of each regular session, drawn from then to the session end
  function openingRange(bars, minutes, sessionOf, isRegular, openTime) {
    const hi = new Array(bars.length).fill(null), lo = new Array(bars.length).fill(null);
    const ranges = {};
    bars.forEach((b, i) => {
      if (!isRegular(i)) return;
      const s = sessionOf(i), t0 = openTime(s);
      if (b.time < t0 + minutes * 60) {
        const r = ranges[s] || (ranges[s] = { hi: -Infinity, lo: Infinity, end: t0 + minutes * 60 });
        r.hi = Math.max(r.hi, b.high); r.lo = Math.min(r.lo, b.low);
      }
    });
    bars.forEach((b, i) => {
      if (!isRegular(i)) return;
      const r = ranges[sessionOf(i)];
      if (r && b.time >= r.end) { hi[i] = r.hi; lo[i] = r.lo; }
    });
    return { hi, lo };
  }
  root.Ind = { sma, ema, wilder, stdev, bollinger, trueRange, atr, keltner, rsi, macd, linreg, squeeze, vwapBands, openingRange };
  if (typeof module !== "undefined") module.exports = root.Ind;
})(typeof window !== "undefined" ? window : globalThis);
