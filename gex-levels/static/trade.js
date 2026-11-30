// Trade view: planner (#1), spread builder (#2), liquidity-aware chain (#3), 0DTE decay (#4).
// Order entry stays in thinkorswim: every contract has a "copy ToS symbol" button.
"use strict";
(function () {
  const BRK = (window.BROKER && window.BROKER.name) || "Schwab";   // active data source, for labels
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const T = { data: null, tab: store.get("tradeTab", "planner"), timer: null, plannerSort: ["rr", -1] };
  const pc = store.get("planner", {});
  const P = { dir: pc.dir || "call", horizon: pc.horizon || "60", qty: pc.qty || 1, liquidOnly: pc.liquidOnly ?? true, ivMode: pc.ivMode || "hold",
              exps: null, entry: null, target: null, stop: null, userTarget: false, userStop: false };
  const S = { exp: null, width: "auto", qty: 1, sel: 0 };
  const C = { exp: null, hideIlliquid: store.get("chainHide", false) };
  const R = 0.04;                     // risk-free rate used for option math
  const YEAR = 365 * 24 * 3600;

  // ---------- math ----------
  function erf(x) { // Abramowitz-Stegun 7.1.26
    const s = Math.sign(x); x = Math.abs(x);
    const t = 1 / (1 + 0.3275911 * x);
    const y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x);
    return s * y;
  }
  const ncdf = (x) => 0.5 * (1 + erf(x / Math.SQRT2));
  function bs(Sx, K, t, iv, call) {
    if (t <= 1e-9 || !iv) return Math.max(0, call ? Sx - K : K - Sx);
    const st = iv * Math.sqrt(t), d1 = (Math.log(Sx / K) + (R + 0.5 * iv * iv) * t) / st, d2 = d1 - st;
    return call ? Sx * ncdf(d1) - K * Math.exp(-R * t) * ncdf(d2) : K * Math.exp(-R * t) * ncdf(-d2) - Sx * ncdf(-d1);
  }
  const probBelow = (spot, x, t, iv) => (x <= 0 ? 0 : 1 - ncdf((Math.log(spot / x) - 0.5 * iv * iv * t) / (iv * Math.sqrt(t))));
  // market mid moved by the model's price change (keeps us anchored to real quotes)
  function valueAt(c, K, call, t, Sx, tAfter, iv, ivLater) {
    const base = bs(T.data.spot, K, t, iv, call), later = bs(Sx, K, Math.max(tAfter, 0), ivLater ?? iv, call);
    return Math.max(Math.max(0, call ? Sx - K : K - Sx) * (tAfter <= 1e-9 ? 1 : 0), c.mid + later - base, 0);
  }

  // ---------- helpers ----------
  const money = (v, d = 0) => (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });
  const pnl = (v) => `<span style="color:${v >= 0 ? "#22c55e" : "#ef4444"}">${v >= 0 ? "+" : ""}${money(v)}</span>`;
  const f2 = (v) => (v == null ? "–" : (+v).toFixed(2));
  const expLabel = (e) => {
    const d = new Date(e.exp + "T12:00:00");
    const s = d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
    return `${s} (${e.dte === 0 ? "0DTE" : e.dte + "DTE"})`;
  };
  const tosDate = (exp) => new Date(exp + "T12:00:00").toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "2-digit" }).toUpperCase().replace(/ /g, " ");
  function liq(c) {
    if (!c || !(c.bid > 0) || !(c.ask > 0)) return { cls: "poor", txt: "no bid", pct: null };
    const pct = (c.ask - c.bid) / ((c.ask + c.bid) / 2) * 100;
    if (pct <= 5 && c.oi >= 500) return { cls: "good", txt: "liquid", pct };
    if (pct <= 12 && c.oi >= 100) return { cls: "ok", txt: "ok", pct };
    return { cls: "poor", txt: "thin", pct };
  }
  function ivOf(e, c) { return c && c.iv ? c.iv : (e.atmIV || T.data.gex.atmIV / 100 || 0.25); }
  async function copy(text, what) {
    try { await navigator.clipboard.writeText(text); }
    catch (e) { const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
    toast(`Copied ${what || text}`, "Paste it into thinkorswim (Active Trader / Trade tab symbol box).");
  }
  function toast(title, small) {
    const t = document.createElement("div");
    t.className = "toast"; t.style.borderLeftColor = "#22d3ee";
    t.innerHTML = `<b>${title}</b><small>${small || ""}</small>`;
    $("toasts").prepend(t); setTimeout(() => t.remove(), 4000);
  }
  window.tradeCopy = (text, what) => copy(text, what);

  // key levels with names, used for targets/stops and charts
  function keyLevels() {
    const g = T.data.gex, out = [];
    if (g.callWall) out.push({ p: g.callWall.strike, n: "Call wall", c: "#22d3ee" });
    if (g.putWall) out.push({ p: g.putWall.strike, n: "Put wall", c: "#aa5aff" });
    if (g.flip) out.push({ p: g.flip, n: "GEX flip", c: "#facc15" });
    (g.levels || []).forEach((l) => { if (!out.some((o) => o.p === l.strike)) out.push({ p: l.strike, n: `GEX ${fmtM(l.net)}`, c: l.net >= 0 ? "#22d3ee" : "#aa5aff" }); });
    const em = g.emBands?.daily;
    if (em) { out.push({ p: em.upper, n: "EM day high", c: "#e5e7eb" }); out.push({ p: em.lower, n: "EM day low", c: "#e5e7eb" }); }
    if (g.pdh) out.push({ p: g.pdh, n: "PDH", c: "#22c55e" });
    if (g.pdl) out.push({ p: g.pdl, n: "PDL", c: "#ef4444" });
    return out.sort((a, b) => a.p - b.p);
  }
  const strikesOf = (e, side) => e.rows.filter((r) => r[side]).map((r) => r.strike);
  function nearestStrike(e, price, side, mode) {
    const ks = strikesOf(e, side);
    if (!ks.length) return null;
    if (mode === "ge") return ks.find((k) => k >= price - 1e-9) ?? ks[ks.length - 1];
    if (mode === "le") return [...ks].reverse().find((k) => k <= price + 1e-9) ?? ks[0];
    return ks.reduce((b, k) => (Math.abs(k - price) < Math.abs(b - price) ? k : b), ks[0]);
  }
  const row = (e, k) => e.rows.find((r) => r.strike === k);
  function gridStep(e) {
    const ks = strikesOf(e, "C"); let step = Infinity;
    for (let i = 1; i < ks.length; i++) if (Math.abs(ks[i] - T.data.spot) / T.data.spot < 0.02) step = Math.min(step, ks[i] - ks[i - 1]);
    return isFinite(step) ? step : 1;
  }
  const expByKey = (k) => T.data.expirations.find((e) => e.exp === k) || T.data.expirations[0];
  // time until you can trade (market closed / pre-market), in years; entries are priced as of then
  const gapYears = (e) => Math.min(e.t, (T.data.secsToOpen || 0) / YEAR);
  // time from now until the planned exit: wait for the open (if closed), then the chosen horizon
  function horizonYears(e) {
    const held = P.horizon === "close" ? (T.data.secsToOpen ? T.data.sessionSecs ?? 0 : T.data.secsToClose ?? 0) : +P.horizon * 60;
    return Math.min(e.t, (T.data.secsToOpen || 0) / YEAR + held / YEAR);
  }

  // ======================= #4 decay / overview cards =======================
  function renderCards() {
    const d = T.data, g = d.gex, e0 = d.expirations[0];
    let html = "";
    const neg = g.netGEX < 0;
    html += `<div class="tcard"><div class="k">Regime</div><div class="v" style="color:${neg ? "#fb923c" : "#22c55e"}">${neg ? "Negative gamma" : "Positive gamma"}</div>
      <div class="s">Net GEX ${fmtM(g.netGEX)} · ${neg ? "breaks can run → debit / directional" : "levels tend to hold → credit / range"}</div></div>`;
    const lv = keyLevels(), above = lv.find((l) => l.p > d.spot), below = [...lv].reverse().find((l) => l.p < d.spot);
    html += `<div class="tcard"><div class="k">${g.symbol?.split(" ")[0] || ""} ${f2(d.spot)}</div>
      <div class="v" style="font-size:13px">▲ ${above ? `${above.n} ${f2(above.p)} <span class="dim">+${f2(above.p - d.spot)}</span>` : "–"}</div>
      <div class="v" style="font-size:13px">▼ ${below ? `${below.n} ${f2(below.p)} <span class="dim">${f2(below.p - d.spot)}</span>` : "–"}</div></div>`;
    if (e0) {
      const k = nearestStrike(e0, d.spot, "C", "near"), r = row(e0, k);
      if (r && r.C && r.P) {
        const dt = Math.min(3600 / YEAR, e0.t);
        const now = bs(d.spot, k, e0.t, ivOf(e0, r.C), true) + bs(d.spot, k, e0.t, ivOf(e0, r.P), false);
        const later = bs(d.spot, k, e0.t - dt, ivOf(e0, r.C), true) + bs(d.spot, k, e0.t - dt, ivOf(e0, r.P), false);
        const decay = (now - later) * 100, straddle = r.C.mid + r.P.mid;
        const callDecay = (bs(d.spot, k, e0.t, ivOf(e0, r.C), true) - bs(d.spot, k, e0.t - dt, ivOf(e0, r.C), true)) * 100;
        const hrs = e0.t * 365 * 24;
        const mins = Math.round(hrs * 60), hh = Math.round(hrs);
        const left = hrs >= 24 ? `${Math.floor(hh / 24)}d ${hh % 24}h` : `${Math.floor(mins / 60)}h ${mins % 60}m`;
        html += `<div class="tcard"><div class="k">Time decay · ${expLabel(e0)} ${k} straddle</div>
          <div class="v">${money(decay)}<span class="dim" style="font-size:12px"> / hour per straddle</span></div>
          <div class="s">ATM call ≈ ${money(callDecay)}/hr · straddle ${money(straddle * 100)} · ${left} to expiry</div></div>`;
        // today's band (after the close the "daily" band is already the next session's)
        const em = g.emBands?.today || (g.emBands?.daily?.next ? null : g.emBands?.daily), pcl = d.prevClose;
        if (em && pcl && d.dayHigh && d.dayLow) {
          const used = Math.max(d.dayHigh - pcl, pcl - d.dayLow) / em.move * 100;
          html += `<div class="tcard"><div class="k">Expected move used today</div>
            <div class="v" style="color:${used >= 100 ? "#ef4444" : used >= 70 ? "#fbbf24" : "#22c55e"}">${used.toFixed(0)}%</div>
            <div class="s">Range ${f2(d.dayLow)}–${f2(d.dayHigh)} vs EM ±${em.move} from ${f2(pcl)} · straddle now prices ±${f2(straddle)} more</div></div>`;
        }
      }
    }
    const ev = (g.events || [])[0];
    if (ev) html += `<div class="tcard" style="border-color:#9a3412"><div class="k">⚡ Event priced</div>
      <div class="v" style="color:#fb923c">±${ev.movePct}% <span style="font-size:13px">($${ev.move})</span></div>
      <div class="s">between ${ev.after || "now"} and ${ev.by} · IV likely falls toward ~${(ev.baseVol * 100).toFixed(0)}% after</div></div>`;
    $("tCards").innerHTML = html;
  }

  // ======================= #1 planner =======================
  function plannerDefaults() {
    const lv = keyLevels(), spot = T.data.spot, minGap = spot * 0.0012;
    if (P.entry == null) P.entry = spot;
    const up = lv.filter((l) => l.p > P.entry + minGap), dn = lv.filter((l) => l.p < P.entry - minGap).reverse();
    if (!P.userTarget) P.target = P.dir === "call" ? up[0]?.p ?? spot * 1.005 : dn[0]?.p ?? spot * 0.995;
    if (!P.userStop) P.stop = P.dir === "call" ? dn[0]?.p ?? spot * 0.997 : up[0]?.p ?? spot * 1.003;
    if (P.exps) {   // drop expirations that are gone (e.g. expired at today's close)
      P.exps = P.exps.filter((x) => T.data.expirations.some((e) => e.exp === x));
      if (!P.exps.length) P.exps = null;
    }
    if (!P.exps) P.exps = T.data.expirations.slice(0, 3).map((e) => e.exp);
  }
  function renderPlanner() {
    plannerDefaults();
    const d = T.data, lv = keyLevels();
    const opt = (sel) => lv.map((l) => `<option value="${l.p}" ${Math.abs(l.p - sel) < 1e-6 ? "selected" : ""}>${l.n} ${f2(l.p)}</option>`).join("");
    const expBoxes = d.expirations.slice(0, 8).map((e) =>
      `<label class="tg"><input type="checkbox" data-exp="${e.exp}" ${P.exps.includes(e.exp) ? "checked" : ""}>${expLabel(e)}</label>`).join("");
    const rows = plannerRows();
    const [sc, sd] = T.plannerSort;
    rows.sort((a, b) => ((a[sc] ?? -1e9) - (b[sc] ?? -1e9)) * sd);
    const th = (c, t) => `<th data-s="${c}">${t}${sc === c ? (sd > 0 ? " ▲" : " ▼") : ""}</th>`;
    $("tBody").innerHTML = `
      <div class="pform">
        <div class="seg"><button data-dir="call" class="${P.dir === "call" ? "active up" : ""}">▲ Long call</button><button data-dir="put" class="${P.dir === "put" ? "active dn" : ""}">▼ Long put</button></div>
        <label>Entry <input id="pEntry" type="number" step="0.01" value="${f2(P.entry)}" style="width:80px"><button id="pReset" title="Reset entry to the current price and default levels">↺</button></label>
        <label>Target <select id="pTarget">${opt(P.target)}<option value="custom">custom…</option></select>
          <input id="pTargetC" type="number" step="0.01" value="${f2(P.target)}" style="width:80px"></label>
        <label>Stop <select id="pStop">${opt(P.stop)}<option value="custom">custom…</option></select>
          <input id="pStopC" type="number" step="0.01" value="${f2(P.stop)}" style="width:80px"></label>
        <label>Reach target within <select id="pHor">
          ${[["15", "15 min"], ["30", "30 min"], ["60", "1 hour"], ["120", "2 hours"], ["close", T.data.secsToOpen ? "next session's close" : "the close"]].map(([v, t]) => `<option value="${v}" ${P.horizon === v ? "selected" : ""}>${t}</option>`).join("")}
        </select></label>
        <label>Contracts <input id="pQty" type="number" min="1" value="${P.qty}" style="width:56px"></label>
        <label>IV at exit <select id="pIV">
          ${[["hold", "Same as now"], ["crush", "After event (IV crush)"], ["down20", "20% lower"], ["up20", "20% higher"]].map(([v, t]) => `<option value="${v}" ${P.ivMode === v ? "selected" : ""}>${t}</option>`).join("")}
        </select></label>
        <label class="tg"><input type="checkbox" id="pLiq" ${P.liquidOnly ? "checked" : ""}>Liquid only</label>
      </div>
      <div class="pform">${expBoxes}</div>
      ${eventBanner(P.exps)}
      ${d.secsToOpen ? `<div class="warn soft" style="margin:6px 0">${d.marketClosed ? "Market closed" : "Before the open"}: P/L assumes you buy at the
        ${d.marketClosed ? "next" : ""} open (in ${Math.floor(Math.round(d.secsToOpen / 60) / 60)}h ${Math.round(d.secsToOpen / 60) % 60}m) and holds for the time you pick from there.
        The hours until the open are not counted as time decay (closed hours carry little risk, which the current prices already reflect).
        Quotes are from the last session and will change at the open.</div>` : ""}
      <div class="dim" style="margin:4px 0 8px">Move ${P.dir === "call" ? "up" : "down"} from ${f2(P.entry)} to <b>${f2(P.target)}</b> (${f2(P.target - P.entry)}), stop at <b>${f2(P.stop)}</b> (${f2(P.stop - P.entry)}).
        Values are estimates from each contract's IV${P.ivMode !== "hold" ? " (IV at exit: " + $("pIV")?.selectedOptions?.[0]?.text + ")" : ""}, assuming you buy at mid and sell at the bid. Not financial advice.</div>
      <table class="ttbl" id="pTbl"><thead><tr>
        ${th("expT", "Expiration")}${th("strike", "Strike")}<th>Bid / Ask</th>${th("spreadPct", "Spread")}${th("absDelta", "Δ")}${th("iv", "IV")}${th("oi", "OI")}
        ${th("cost", "Cost")}${th("plT", "P/L @ target")}${th("retT", "% @ target")}${th("plS", "P/L @ stop")}${th("rr", "Reward : risk")}${th("be", "Breakeven @ exp")}<th></th>
      </tr></thead><tbody>${rows.map((r) => `<tr class="${r.liq.cls}">
        <td>${expLabel(r.e)}</td><td><b>${r.strike}</b> ${P.dir === "call" ? "C" : "P"}</td>
        <td>${f2(r.c.bid)} / ${f2(r.c.ask)}</td><td><span class="lq ${r.liq.cls}">${r.liq.pct == null ? "–" : r.liq.pct.toFixed(1) + "%"}</span></td>
        <td>${r.c.delta == null ? "–" : r.c.delta.toFixed(2)}</td><td>${(r.iv * 100).toFixed(1)}%</td><td>${r.c.oi.toLocaleString()}</td>
        <td>${money(r.cost)}</td><td>${pnl(r.plT)}</td><td>${r.retT >= 0 ? "+" : ""}${r.retT.toFixed(0)}%</td><td>${pnl(r.plS)}</td>
        <td><b>${r.rr == null ? "–" : r.rr.toFixed(2)}</b></td><td>${f2(r.be)}</td>
        <td><button class="cp" data-cp="${r.c.tos}">Copy ${r.c.tos}</button></td></tr>`).join("") ||
        `<tr><td colspan="14" class="dim">No contracts match. Untick "Liquid only" or pick more expirations.</td></tr>`}</tbody></table>`;
    // events
    $("tBody").querySelectorAll("[data-dir]").forEach((b) => b.onclick = () => { P.dir = b.dataset.dir; P.userTarget = P.userStop = false; savePlanner(); renderPlanner(); });
    $("tBody").querySelector("#pReset")?.addEventListener("click", () => { P.entry = T.data.spot; P.userEntry = P.userTarget = P.userStop = false; renderPlanner(); });
    $("pEntry").onchange = () => { P.entry = +$("pEntry").value; P.userEntry = true; P.userTarget = P.userStop = false; renderPlanner(); };
    const lvlSel = (id, cid, key, flag) => {
      $(id).onchange = () => { if ($(id).value !== "custom") { P[key] = +$(id).value; P[flag] = true; renderPlanner(); } else $(cid).focus(); };
      $(cid).onchange = () => { P[key] = +$(cid).value; P[flag] = true; renderPlanner(); };
    };
    lvlSel("pTarget", "pTargetC", "target", "userTarget");
    lvlSel("pStop", "pStopC", "stop", "userStop");
    $("pHor").onchange = () => { P.horizon = $("pHor").value; savePlanner(); renderPlanner(); };
    $("pQty").onchange = () => { P.qty = Math.max(1, +$("pQty").value | 0); savePlanner(); renderPlanner(); };
    $("pLiq").onchange = () => { P.liquidOnly = $("pLiq").checked; savePlanner(); renderPlanner(); };
    $("pIV").onchange = () => { P.ivMode = $("pIV").value; savePlanner(); renderPlanner(); };
    $("tBody").querySelectorAll("[data-exp]").forEach((cb) => cb.onchange = () => {
      P.exps = [...$("tBody").querySelectorAll("[data-exp]:checked")].map((x) => x.dataset.exp); renderPlanner();
    });
    $("pTbl").querySelectorAll("th[data-s]").forEach((h) => h.onclick = () => {
      T.plannerSort = [h.dataset.s, T.plannerSort[0] === h.dataset.s ? -T.plannerSort[1] : -1]; renderPlanner();
    });
  }
  function savePlanner() { store.set("planner", { dir: P.dir, horizon: P.horizon, qty: P.qty, liquidOnly: P.liquidOnly, ivMode: P.ivMode }); }
  // IV the contract has when you exit, under the chosen assumption
  function ivAfter(e, c, iv) {
    if (P.ivMode === "down20") return iv * 0.8;
    if (P.ivMode === "up20") return iv * 1.2;
    if (P.ivMode === "crush") {
      const ev = (T.data.gex.events || []).find((x) => x.exIV && x.exIV[e.exp] != null);
      if (ev && e.atmIV) return Math.max(0.03, iv * ev.exIV[e.exp] / e.atmIV);   // keep this strike's skew
    }
    return iv;
  }
  function eventBanner(exps) {
    const evs = (T.data.gex.events || []).filter((ev) => exps.some((x) => x >= ev.by));
    if (!evs.length) return "";
    const ev = evs[0];
    return `<div class="warn soft" style="margin:6px 0">⚡ Options price an extra <b>±${ev.movePct}% ($${ev.move})</b> move between
      ${ev.after || "now"} and ${ev.by} (usually earnings or a data release). If it happens before you exit, IV typically drops toward
      ~${(ev.baseVol * 100).toFixed(0)}%, which lowers option values even if price moves your way.
      ${T.tab === "planner" ? 'Set <b>IV at exit → "After event (IV crush)"</b> to model it.' : ""}</div>`;
  }
  function plannerRows() {
    const d = T.data, side = P.dir === "call" ? "C" : "P", call = side === "C", out = [];
    for (const e of d.expirations.filter((x) => P.exps.includes(x.exp))) {
      const h = horizonYears(e), tA = e.t - h;
      for (const r of e.rows) {
        const c = r[side]; if (!c || !(c.mid > 0)) continue;
        const dl = c.delta != null ? Math.abs(c.delta) : null;
        if (dl != null ? dl < 0.12 || dl > 0.85 : Math.abs(r.strike / d.spot - 1) > 0.03) continue;
        const L = liq(c);
        if (P.liquidOnly && L.cls === "poor") continue;
        const iv = ivOf(e, c), half = (c.ask - c.bid) / 2;
        // the planner's entry may differ from spot: shift the entry value too
        // closed hours (overnight / weekend / holiday) carry almost no variance: keep the option's total
        // variance to expiry (iv² · t) and spread it over the time that is left once trading resumes,
        // so the wait until the open is not counted as time decay
        const g = gapYears(e), wscale = g > 0 && e.t - g > 1e-9 ? Math.sqrt(e.t / (e.t - g)) : 1;
        const entryVal = valueAt(c, r.strike, call, e.t, P.entry, e.t - g, iv, iv * wscale);
        const ivX = ivAfter(e, c, iv) * wscale;
        const vT = valueAt(c, r.strike, call, e.t, P.target, tA, iv, ivX), vS = valueAt(c, r.strike, call, e.t, P.stop, tA, iv, ivX);
        const mult = 100 * P.qty;
        const plT = (vT - half - entryVal) * mult, plS = (vS - half - entryVal) * mult;
        out.push({ e, c, strike: r.strike, liq: L, iv, expT: e.t, absDelta: dl, spreadPct: L.pct ?? 99, oi: c.oi,
          cost: entryVal * mult, plT, plS, rr: plS < 0 ? plT / -plS : null, retT: entryVal > 0 ? plT / (entryVal * mult) * 100 : 0,
          be: call ? r.strike + entryVal : r.strike - entryVal });
      }
    }
    return out;
  }

  // ======================= #2 spreads =======================
  const FILL = 0.5;   // assume fills halfway between mid and the natural price
  function legs(e, list) { // list: [[side, strike, +1/-1]]
    return list.map(([side, k, q]) => {
      const r = row(e, k); if (!r || !r[side]) return null;
      const c = r[side], mid = c.mid, px = q > 0 ? mid + (Math.max(c.ask, mid) - mid) * FILL : mid - (mid - Math.min(c.bid, mid)) * FILL;
      return { side, k, q, c, px, iv: ivOf(e, c) };
    });
  }
  function payoffAt(ls, Sx, t) { // per 1 spread, in $, at the likely fill (t = years left for the "now" curve, 0 = expiry)
    return ls.reduce((a, l) => a + l.q * ((t > 0 ? l.c.mid + bs(Sx, l.k, t, l.iv, l.side === "C") - bs(T.data.spot, l.k, t, l.iv, l.side === "C")
      : Math.max(0, l.side === "C" ? Sx - l.k : l.k - Sx)) - l.px), 0) * 100;
  }
  function analyse(e, ls) {
    const spot = T.data.spot, iv = e.atmIV || 0.25;
    const ks = ls.map((l) => l.k), lo = Math.min(...ks), hi = Math.max(...ks), w = Math.max(hi - lo, spot * 0.01);
    const x0 = Math.min(lo - w * 1.5, spot * 0.97), x1 = Math.max(hi + w * 1.5, spot * 1.03), N = 600;
    let maxP = -Infinity, maxL = Infinity, bes = [], prev = null, pop = 0;
    for (let i = 0; i <= N; i++) {
      const x = x0 + (x1 - x0) * i / N, v = payoffAt(ls, x, 0);
      maxP = Math.max(maxP, v); maxL = Math.min(maxL, v);
      if (prev && (prev.v < 0) !== (v < 0)) bes.push(prev.x + (x - prev.x) * (-prev.v) / (v - prev.v));
      if (prev && (prev.v + v) / 2 > 0) pop += probBelow(spot, x, e.t, iv) - probBelow(spot, prev.x, e.t, iv);
      prev = { x, v };
    }
    // tails beyond the grid
    if (payoffAt(ls, x1, 0) > 0) pop += 1 - probBelow(spot, x1, e.t, iv);
    if (payoffAt(ls, x0, 0) > 0) pop += probBelow(spot, x0, e.t, iv);
    const net = ls.reduce((a, l) => a + l.q * l.c.mid, 0);                         // >0 debit, <0 credit (at mid)
    const fill = ls.reduce((a, l) => a + l.q * l.px, 0);                           // likely fill
    const nat = ls.reduce((a, l) => a + (l.q > 0 ? l.c.ask : -l.c.bid), 0);
    // a real spread must have both a possible profit and a possible loss; a credit can't exceed the wing width
    const sides = ["P", "C"].map((sd) => ls.filter((l) => l.side === sd)).filter((g) => g.length === 2);
    const widest = Math.max(0, ...sides.map((g) => Math.abs(g[0].k - g[1].k)));
    const problems = [];
    if (!(maxL < 0) || !(maxP > 0)) problems.push("the quotes give an impossible result (no possible loss or no possible profit)");
    if (fill < 0 && -fill >= widest) problems.push(`the credit (${(-fill).toFixed(2)}) is not less than the wing width (${widest})`);
    if (fill > 0 && fill >= widest) problems.push(`the debit (${fill.toFixed(2)}) is not less than the spread width (${widest})`);
    if (nat >= 0 === fill < 0) problems.push(`at the natural price this flips to a ${nat > 0 ? "debit" : "credit"} of ${Math.abs(nat).toFixed(2)}`);
    const thin = ls.filter((l) => liq(l.c).cls === "poor").map((l) => `${l.k} ${l.side === "C" ? "call" : "put"}`);
    return { maxP, maxL, bes, pop: Math.max(0, Math.min(1, pop)), net, nat, fill, x0, x1, problems, thin };
  }
  function spreadTemplates(e) {
    const d = T.data, g = d.gex, spot = d.spot, step = gridStep(e);
    const ivK = Math.min(3, Math.max(1, (e.atmIV || 0.3) / 0.35));            // wider wings for high-IV names
    const W = S.width === "auto" ? Math.max(2 * step, Math.round(spot * 0.008 * ivK / step) * step) : +S.width;
    const lv = keyLevels();
    const nextUp = lv.find((l) => l.p > spot * 1.001), nextDn = [...lv].reverse().find((l) => l.p < spot * 0.999);
    // expected move to THIS expiration (its at-the-money straddle), measured from the current price.
    // (The daily band is for today only and is anchored at yesterday's close, so it can be far from
    // where price is now and is the wrong size for a spread that expires next week.)
    const ka = nearestStrike(e, spot, "C", "near"), ra = row(e, ka);
    const emX = ra && ra.C && ra.P && ra.C.mid > 0 && ra.P.mid > 0 ? ra.C.mid + ra.P.mid
      : 0.8 * spot * (e.atmIV || 0.3) * Math.sqrt(e.t);
    const T_ = [];
    // bull call debit
    let L1 = nearestStrike(e, spot, "C", "ge"), S1 = nextUp ? nearestStrike(e, nextUp.p, "C", "le") : null;
    if (!S1 || S1 - L1 < W) S1 = nearestStrike(e, L1 + W, "C", "ge");     // at least one wing width wide
    T_.push({ id: "bcd", name: "Bull call debit spread", kind: "debit", dirn: "up",
      why: `Buy the ${L1} call, sell the ${S1} call.${nextUp ? ` Next level up: ${nextUp.n} ${f2(nextUp.p)}.` : ""} Profits if price moves up through the levels.`,
      ls: legs(e, [["C", L1, 1], ["C", S1, -1]]), tos: (n) => `BUY +${S.qty} VERTICAL ${sym()} 100 ${tosDate(e.exp)} ${L1}/${S1} CALL @${n} LMT` });
    // bear put debit
    let L2 = nearestStrike(e, spot, "P", "le"), S2 = nextDn ? nearestStrike(e, nextDn.p, "P", "ge") : null;
    if (!S2 || L2 - S2 < W) S2 = nearestStrike(e, L2 - W, "P", "le");
    T_.push({ id: "bpd", name: "Bear put debit spread", kind: "debit", dirn: "down",
      why: `Buy the ${L2} put, sell the ${S2} put.${nextDn ? ` Next level down: ${nextDn.n} ${f2(nextDn.p)}.` : ""} Profits if price moves down through the levels.`,
      ls: legs(e, [["P", L2, 1], ["P", S2, -1]]), tos: (n) => `BUY +${S.qty} VERTICAL ${sym()} 100 ${tosDate(e.exp)} ${L2}/${S2} PUT @${n} LMT` });
    // bull put credit (below put wall / EM low)
    // sell beyond the farther of the put wall and the expected-move low
    const pCands = [g.putWall && g.putWall.strike < spot ? g.putWall.strike : null, spot - emX].filter((x) => x != null);
    const pAnchor = Math.min(...pCands, spot - step);   // always below the current price
    const SP = nearestStrike(e, pAnchor, "P", "le"), LP = nearestStrike(e, SP - W, "P", "le");
    T_.push({ id: "bpc", name: "Bull put credit spread", kind: "credit", dirn: "up",
      why: `Sell the ${SP} put, buy the ${LP} put, at/below ${f2(pAnchor)}: beyond the put wall and the expected move to ${expLabel(e).split(" (")[0]} (${f2(spot)} − ${f2(emX)}). Profits if price stays above ${SP}.`,
      ls: legs(e, [["P", SP, -1], ["P", LP, 1]]), tos: (n) => `SELL -${S.qty} VERTICAL ${sym()} 100 ${tosDate(e.exp)} ${SP}/${LP} PUT @${n} LMT` });
    // bear call credit (above call wall / EM high)
    const cCands = [g.callWall && g.callWall.strike > spot ? g.callWall.strike : null, spot + emX].filter((x) => x != null);
    const cAnchor = Math.max(...cCands, spot + step);   // always above the current price
    const SC = nearestStrike(e, cAnchor, "C", "ge"), LC = nearestStrike(e, SC + W, "C", "ge");
    T_.push({ id: "bcc", name: "Bear call credit spread", kind: "credit", dirn: "down",
      why: `Sell the ${SC} call, buy the ${LC} call, at/above ${f2(cAnchor)}: beyond the call wall and the expected move to ${expLabel(e).split(" (")[0]} (${f2(spot)} + ${f2(emX)}). Profits if price stays below ${SC}.`,
      ls: legs(e, [["C", SC, -1], ["C", LC, 1]]), tos: (n) => `SELL -${S.qty} VERTICAL ${sym()} 100 ${tosDate(e.exp)} ${SC}/${LC} CALL @${n} LMT` });
    // iron condor
    T_.push({ id: "ic", name: "Iron condor", kind: "credit", dirn: "range",
      why: `Sell the ${SP}/${LP} put spread and the ${SC}/${LC} call spread, both outside the walls and the expected move to expiration (±${f2(emX)}). Profits if price stays between ${SP} and ${SC}.`,
      ls: legs(e, [["P", SP, -1], ["P", LP, 1], ["C", SC, -1], ["C", LC, 1]]),
      tos: (n) => `SELL -${S.qty} IRON CONDOR ${sym()} 100 ${tosDate(e.exp)} ${SC}/${LC}/${SP}/${LP} CALL/PUT @${n} LMT` });
    return T_.filter((t) => t.ls.every(Boolean) && new Set(t.ls.map((l) => l.side + l.k)).size === t.ls.length);
  }
  const sym = () => (T.data.gex.symbol || "").split(" ")[0];
  function payoffSvg(e, t, a) {
    const W = 470, H = 190, pad = 34, ls = t.ls, N = 160;
    const xs = [...Array(N + 1)].map((_, i) => a.x0 + (a.x1 - a.x0) * i / N);
    const ex = xs.map((x) => payoffAt(ls, x, 0)), nw = xs.map((x) => payoffAt(ls, x, e.t));
    const yMin = Math.min(...ex, ...nw), yMax = Math.max(...ex, ...nw), yr = (yMax - yMin) || 1;
    const X = (x) => pad + (x - a.x0) / (a.x1 - a.x0) * (W - pad - 6), Y = (y) => 8 + (yMax - y) / yr * (H - 30);
    const path = (ys) => ys.map((y, i) => `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(y).toFixed(1)}`).join("");
    let svg = `<svg viewBox="0 0 ${W} ${H}" class="payoff">`;
    // profit (green) / loss (red) fill, split at the zero line
    const z = Y(0), fill = `${path(ex)}L${X(a.x1)},${z}L${X(a.x0)},${z}Z`;
    svg += `<defs><clipPath id="pp${t.id}"><rect x="0" y="0" width="${W}" height="${z}"/></clipPath>
      <clipPath id="pl${t.id}"><rect x="0" y="${z}" width="${W}" height="${H - z}"/></clipPath></defs>`;
    svg += `<path d="${fill}" fill="rgba(34,197,94,.16)" clip-path="url(#pp${t.id})"/><path d="${fill}" fill="rgba(239,68,68,.14)" clip-path="url(#pl${t.id})"/>`;
    svg += `<line x1="${pad}" x2="${W - 6}" y1="${Y(0)}" y2="${Y(0)}" stroke="#4b5563"/>`;
    keyLevels().filter((l) => l.p > a.x0 && l.p < a.x1).forEach((l) => {
      svg += `<line x1="${X(l.p)}" x2="${X(l.p)}" y1="6" y2="${H - 22}" stroke="${l.c}" stroke-opacity=".55" stroke-dasharray="3 3"/>`;
      svg += `<text x="${X(l.p) + 2}" y="${H - 24}" fill="${l.c}" font-size="9" transform="rotate(-90 ${X(l.p) + 2} ${H - 24})">${l.n.replace("GEX ", "")}</text>`;
    });
    svg += `<line x1="${X(T.data.spot)}" x2="${X(T.data.spot)}" y1="6" y2="${H - 22}" stroke="#e5e7eb" stroke-width="1.5"/>`;
    svg += `<path d="${path(nw)}" fill="none" stroke="#9ca3af" stroke-dasharray="4 3" stroke-width="1.5"/>`;
    svg += `<path d="${path(ex)}" fill="none" stroke="${t.kind === "debit" ? "#22d3ee" : "#fbbf24"}" stroke-width="2.2"/>`;
    [a.x0, (a.x0 + a.x1) / 2, a.x1].forEach((x) => svg += `<text x="${X(x)}" y="${H - 6}" fill="#7d8594" font-size="10" text-anchor="middle">${x.toFixed(0)}</text>`);
    svg += `<text x="2" y="${Y(yMax) + 9}" fill="#22c55e" font-size="10">${money(yMax)}</text><text x="2" y="${Y(yMin) - 2}" fill="#ef4444" font-size="10">${money(yMin)}</text>`;
    return svg + "</svg>";
  }
  function renderSpreads() {
    const d = T.data, e = expByKey(S.exp || d.expirations[0].exp); S.exp = e.exp;
    const neg = d.gex.netGEX < 0;
    const temps = spreadTemplates(e);
    const step = gridStep(e);
    const widths = [1, 2, 3, 5, 10].map((m) => m * step);
    $("tBody").innerHTML = `
      <div class="pform">
        <label>Expiration <select id="sExp">${d.expirations.map((x) => `<option value="${x.exp}" ${x.exp === e.exp ? "selected" : ""}>${expLabel(x)}</option>`).join("")}</select></label>
        <label>Wing width <select id="sW"><option value="auto">auto</option>${widths.map((w) => `<option value="${w}" ${+S.width === w ? "selected" : ""}>${w}</option>`).join("")}</select></label>
        <label>Quantity <input id="sQty" type="number" min="1" value="${S.qty}" style="width:56px"></label>
        <span class="dim">Regime: <b style="color:${neg ? "#fb923c" : "#22c55e"}">${neg ? "negative gamma → debit spreads fit better" : "positive gamma → credit spreads / condors fit better"}</b></span>
      </div>
      ${eventBanner([e.exp])}
      <div class="sgrid">${temps.map((t, i) => {
        const a = analyse(e, t.ls), credit = a.net < 0, q = S.qty;
        const fits = (neg ? t.kind === "debit" : t.kind === "credit") && !a.problems.length;
        const price = Math.abs(a.fill).toFixed(2), mid = Math.abs(a.net).toFixed(2), natural = Math.abs(a.nat).toFixed(2);
        const bad = a.problems.length > 0;
        const rr = a.maxL < 0 ? a.maxP / -a.maxL : null;
        return `<div class="scard ${fits ? "fit" : ""}">
          <div class="shead"><b>${t.name}</b>${fits ? '<span class="pill pos">fits regime</span>' : ""}</div>
          <div class="dim" style="font-size:12px">${t.why}</div>
          <table class="legs">${t.ls.map((l) => `<tr><td style="color:${l.q > 0 ? "#22c55e" : "#ef4444"}">${l.q > 0 ? "BUY" : "SELL"}</td>
            <td>${l.k} ${l.side === "C" ? "call" : "put"}</td><td>${f2(l.c.bid)} / ${f2(l.c.ask)}</td><td><span class="lq ${liq(l.c).cls}">${liq(l.c).txt}</span></td>
            <td><button class="cp" data-cp="${l.c.tos}">Copy ${l.c.tos}</button></td></tr>`).join("")}</table>
          ${bad ? `<div class="warn">⚠ Not tradable as priced: ${a.problems.join("; ")}. The bid/ask quotes are too wide or the wings too narrow. Try a wider wing width or another expiration.</div>` : ""}
          ${!bad && a.thin.length ? `<div class="warn soft">Thin legs (${a.thin.join(", ")}): expect fills worse than shown.</div>` : ""}
          <div class="snums" style="${bad ? "opacity:.35" : ""}">
            <div><span class="k">${credit ? "Credit" : "Debit"} (likely)</span><b>${price}</b> <span class="dim">mid ${mid} · natural ${natural}</span></div>
            <div><span class="k">Max profit</span>${pnl(a.maxP * q)}</div>
            <div><span class="k">Max loss</span>${pnl(a.maxL * q)}</div>
            <div><span class="k">Reward : risk</span><b>${rr == null ? "–" : rr.toFixed(2)}</b></div>
            <div><span class="k">Breakeven</span>${a.bes.map(f2).join(" / ") || "–"}</div>
            <div><span class="k">Prob. of profit*</span><b>${bad ? "–" : (a.pop * 100).toFixed(0) + "%"}</b></div>
          </div>
          ${bad ? "" : payoffSvg(e, t, a)}
          <div class="tosline"><code>${t.tos(price)}</code><button class="cp" data-cp="${t.tos(price)}" data-what="order description">Copy</button></div>
        </div>`;
      }).join("")}</div>
      <div class="dim" style="margin-top:8px">Solid line = P/L at expiration, dashed = estimated P/L now; vertical lines = GEX levels, white = price.
        Prices assume you fill halfway between the mid and the natural price.
        *Probability from the at-the-money IV (lognormal), a rough guide only. In thinkorswim build the spread from the Trade tab (right-click a strike → Buy/Sell → Vertical or Iron Condor) and match the strikes and limit price shown. Not financial advice.</div>`;
    $("sExp").onchange = () => { S.exp = $("sExp").value; renderSpreads(); };
    $("sW").onchange = () => { S.width = $("sW").value; renderSpreads(); };
    $("sQty").onchange = () => { S.qty = Math.max(1, +$("sQty").value | 0); renderSpreads(); };
  }

  // ======================= #3 chain =======================
  function renderChain() {
    const d = T.data, e = expByKey(C.exp || d.expirations[0].exp); C.exp = e.exp;
    const g = d.gex, hm = g.heatmap, ci = hm ? hm.expirations.indexOf(e.exp) : -1;
    const gexAt = (k) => {
      if (ci >= 0) { const r = hm.rows.find((x) => x.strike === k); if (r) return r.cells[ci]; }
      return (g.byStrike || []).find((x) => x.strike === k)?.net ?? 0;
    };
    const maxG = Math.max(1e-9, ...e.rows.map((r) => Math.abs(gexAt(r.strike))));
    const tags = (k) => [g.callWall?.strike === k && "CW", g.putWall?.strike === k && "PW",
      g.flip && Math.abs(g.flip - k) < gridStep(e) / 2 && "FLIP", (g.levels || []).slice(0, 4).some((l) => l.strike === k) && "LVL"].filter(Boolean);
    const atm = nearestStrike(e, d.spot, "C", "near");
    const cell = (c, side, k) => {
      if (!c) return `<td colspan="6"></td>`;
      const L = liq(c), itm = side === "C" ? k < d.spot : k > d.spot;
      const cls = `${L.cls === "poor" ? "thin" : ""} ${itm ? "itm" : ""}`;
      const oi = c.oi.toLocaleString(), vol = c.vol.toLocaleString(), iv = c.iv ? (c.iv * 100).toFixed(1) + "%" : "–";
      const dl = c.delta == null ? "–" : c.delta.toFixed(2);
      const cols = side === "C" ? [oi, vol, iv, dl, f2(c.bid), f2(c.ask)] : [f2(c.bid), f2(c.ask), dl, iv, vol, oi];
      return cols.map((v) => `<td class="${cls} q" data-cp="${c.tos}" title="Click to copy ${c.tos} · spread ${L.pct == null ? "–" : L.pct.toFixed(1) + "%"}">${v}</td>`).join("");
    };
    const rows = e.rows.filter((r) => !C.hideIlliquid || [r.C, r.P].some((c) => c && liq(c).cls !== "poor"));
    $("tBody").innerHTML = `
      <div class="pform">
        <label>Expiration <select id="cExp">${d.expirations.map((x) => `<option value="${x.exp}" ${x.exp === e.exp ? "selected" : ""}>${expLabel(x)}</option>`).join("")}</select></label>
        <label class="tg"><input type="checkbox" id="cHide" ${C.hideIlliquid ? "checked" : ""}>Hide illiquid strikes</label>
        <span class="dim">Click any price to copy the thinkorswim symbol. Faded = wide bid/ask (&gt;12%) or open interest under 100. Strike color = net GEX at that strike for this expiration.</span>
      </div>
      <table class="ttbl chain"><thead>
        <tr><th>Call OI</th><th>Vol</th><th>IV</th><th>Δ</th><th>Bid</th><th>Ask</th><th style="text-align:center">Strike</th>
            <th>Put Bid</th><th>Ask</th><th>Δ</th><th>IV</th><th>Vol</th><th>OI</th></tr></thead>
      <tbody>${rows.map((r) => {
        const gv = gexAt(r.strike), tA = Math.min(1, Math.sqrt(Math.abs(gv) / maxG));
        const bg = gv >= 0 ? `rgba(34,211,238,${0.08 + 0.6 * tA})` : `rgba(170,90,255,${0.08 + 0.6 * tA})`;
        return `<tr class="${r.strike === atm ? "atm" : ""}">${cell(r.C, "C", r.strike)}
          <td class="k" style="background:${bg}" title="Net GEX ${fmtM(gv)}"><b>${r.strike}</b> ${tags(r.strike).map((t) => `<span class="tag">${t}</span>`).join("")}</td>
          ${cell(r.P, "P", r.strike)}</tr>`;
      }).join("")}</tbody></table>`;
    $("cExp").onchange = () => { C.exp = $("cExp").value; renderChain(); };
    $("cHide").onchange = () => { C.hideIlliquid = $("cHide").checked; store.set("chainHide", C.hideIlliquid); renderChain(); };
    const tr = $("tBody").querySelector("tr.atm");
    if (tr && !C.scrolled) {   // scroll the ATM strike into view inside the trade panel only
      const box = $("trade"); box.scrollTop += tr.getBoundingClientRect().top - box.getBoundingClientRect().top - box.clientHeight / 2;
      C.scrolled = true;
    }
  }

  // ======================= ④ positions =======================
  const PZ = { data: null, err: null };
  async function loadPositions() {
    try {
      const r = await fetch("/api/positions"); const d = await r.json();
      if (!r.ok || d.error) throw new Error(d.error || r.statusText);
      PZ.data = d; PZ.err = null;
    } catch (e) { PZ.err = e.message; }
  }
  const sgn = (v, d = 0) => `<span style="color:${v >= 0 ? "#22c55e" : "#ef4444"}">${v >= 0 ? "+" : ""}${(+v).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d })}</span>`;
  function renderPositions() {
    if (PZ.err) { $("tBody").innerHTML = `<div class="warn">${esc(PZ.err)}</div>`; return; }
    const d = PZ.data;
    if (!d) { $("tBody").innerHTML = `<div class="dim">Loading positions…</div>`; return; }
    const staleNote = d.stale ? `<div class="warn" style="margin-bottom:8px">⚠ ${esc(d.stale)}</div>` : "";
    const acc = staleNote + d.accounts.map((a) => `<div class="tcard"><div class="k">Account ${a.account} · ${a.type || ""}</div>
      <div class="v">${money(a.netLiq)}</div><div class="s">Day P/L ${pnl(a.dayPL)} · buying power ${money(a.buyingPower)} · ${a.positions} positions</div></div>`).join("");
    const na = `<span class="dim" title="${BRK} returned no quote/greeks for an option here">–</span>`;
    const tot = d.totals.map((t) => `<tr><td><b>${t.underlying}</b></td><td>${t.undPrice ? f2(t.undPrice) : "–"}</td>
      <td>${t.greeks === false ? na : sgn(t.delta, 0)}</td><td>${t.greeks === false || t.dollarDelta == null ? na : pnl(t.dollarDelta)}</td>
      <td>${t.greeks === false ? na : sgn(t.gamma, 1)}</td><td>${t.greeks === false ? na : pnl(t.theta)}</td><td>${t.greeks === false ? na : sgn(t.vega, 0)}</td>
      <td>${pnl(t.dayPL)}</td><td>${pnl(t.openPL)}</td></tr>`).join("");
    const rows = d.positions.map((p) => {
      const opt = p.type === "OPTION";
      const be = opt && p.breakeven ? `${f2(p.breakeven)}${p.undPrice ? ` <span class="dim">(${p.breakeven - p.undPrice >= 0 ? "+" : ""}${f2(p.breakeven - p.undPrice)})</span>` : ""}` : "";
      const noG = opt && p.greeks === false;
      return `<tr><td>${p.account}</td><td><b>${opt ? `${p.underlying} ${p.exp ? p.exp.slice(5) : ""} ${p.strike}${p.cp}` : p.symbol}</b></td>
        <td>${sgn(p.qty, 0)}</td><td>${f2(p.avg)}</td><td>${f2(p.mark)}</td><td>${pnl(p.dayPL)}</td><td>${pnl(p.openPL)}</td>
        <td>${noG ? na : sgn(p.delta, 0)}</td><td>${opt ? (noG ? na : pnl(p.theta)) : ""}</td><td>${opt ? (p.dte ?? "") : ""}</td><td>${be}</td>
        <td>${opt ? `<button class="cp" data-cp="${p.tos}">Copy ${p.tos}</button>` : ""}</td></tr>`;
    }).join("");
    $("tBody").innerHTML = `
      <div class="tcardrow" style="margin:4px 0 10px">${acc}</div>
      <h4 style="margin:6px 0">Risk by underlying</h4>
      <table class="ttbl"><thead><tr><th>Underlying</th><th>Price</th><th>Delta (shares)</th><th>$ Delta</th><th>Gamma</th><th>Theta / day</th><th>Vega</th><th>Day P/L</th><th>Open P/L</th></tr></thead><tbody>${tot}</tbody></table>
      <h4 style="margin:14px 0 6px">Positions</h4>
      <table class="ttbl"><thead><tr><th>Acct</th><th>Position</th><th>Qty</th><th>Avg</th><th>Mark</th><th>Day P/L</th><th>Open P/L</th><th>Delta</th><th>Theta / day</th><th>DTE</th><th>Breakeven (vs price)</th><th></th></tr></thead><tbody>${rows || '<tr><td colspan="12" class="dim">No open positions.</td></tr>'}</tbody></table>
      <div class="dim" style="margin-top:8px">Read-only from ${BRK} ${d.demo ? "(sample positions)" : ""} · updated ${d.updated} · greeks are per position (contracts × 100). This view can't place or change orders.</div>`;
  }

  // ======================= ⑤ flow =======================
  const FL = { data: null, timer: null, oi: null };
  async function loadFlow() {
    try { const r = await fetch(`/api/flow?symbol=${encodeURIComponent(symbol)}`); FL.data = await r.json(); }
    catch (e) { FL.data = { status: "off", msg: e.message }; }
    try { const r = await fetch(`/api/oichange?symbol=${encodeURIComponent(symbol)}`); FL.oi = await r.json(); }
    catch (e) { FL.oi = { error: e.message }; }
    if (T.tab === "flow" && !busyInput()) render();
  }
  // yesterday's bought/sold flow vs this morning's open-interest change: which positions were really opened
  function oiChangeHtml() {
    const o = FL.oi;
    if (!o || o.error) return o && o.error ? `<div class="warn soft">Open-interest change unavailable: ${o.error}</div>` : "";
    const rows = (o.rows || []).filter((r) => Math.abs(r.dOI) >= 1);
    if (!o.to || !rows.length) return `<h4 style="margin:14px 0 6px">Open-interest change</h4><div class="dim">Nothing yet. After a day with the app running during the session,
      the next morning's open-interest change shows here: which strikes had positions opened or closed, and by whom (estimated).</div>`;
    const n = (v) => Math.round(v).toLocaleString();
    const read = (r) => {
      if (r.dOI < 0) return `<span class="dim">${n(-r.dOI)} closed</span>`;
      if (!r.flow || (r.openL + r.openS) <= 0) return `<span class="dim">opened, no flow seen</span>`;
      const side = r.cp === "C" ? "calls" : "puts";
      if (r.openL > r.openS * 1.5) return `<b style="color:${r.cp === "C" ? "#22c55e" : "#ef4444"}">customers bought ${side}</b> <span class="dim">→ dealers short</span>`;
      if (r.openS > r.openL * 1.5) return `<b style="color:${r.cp === "C" ? "#ef4444" : "#22c55e"}">customers sold ${side}</b> <span class="dim">→ dealers long</span>`;
      return `<span class="dim">opened, mixed</span>`;
    };
    const tr = rows.map((r) => `<tr><td><b>${r.strike}</b> ${r.cp === "C" ? "call" : "put"}</td><td style="color:${r.dOI >= 0 ? "#e5e7eb" : "#9aa3b2"}">${r.dOI >= 0 ? "+" : ""}${n(r.dOI)}</td>
      <td>${r.flow ? n(r.bought) : "–"}</td><td>${r.flow ? n(r.sold) : "–"}</td><td>${read(r)}</td></tr>`).join("");
    return `<h4 style="margin:14px 0 6px">Open-interest change ${o.demo ? "(sample data)" : `· ${o.from} → ${o.to}`}</h4>
      <table class="ttbl"><thead><tr><th>Contract</th><th>Change in OI</th><th>Bought (flow)</th><th>Sold (flow)</th><th>Reading (estimate)</th></tr></thead><tbody>${tr}</tbody></table>
      <div class="dim" style="margin-top:6px">New open interest is assigned to the side that traded aggressively the day before; falling open interest means positions were closed.
        This is what the "Dealers: flow-adjusted" setting uses. Strikes within 5% of price.</div>`;
  }
  function renderFlow() {
    const d = FL.data;
    if (!d) { $("tBody").innerHTML = `<div class="dim">Loading flow…</div>`; return; }
    if (!d.totals) { $("tBody").innerHTML = `<div class="warn soft">${d.msg || "No flow yet."}</div>${oiChangeHtml()}`; return; }
    const t = d.totals;
    // compact dollars: $850K, $12.4M, $1.2B
    const k = (v) => { const a = Math.abs(v), s = v < 0 ? "-$" : "$";
      return a >= 1e9 ? s + (a / 1e9).toFixed(2) + "B" : a >= 1e6 ? s + (a / 1e6).toFixed(1) + "M" : s + Math.round(a / 1000).toLocaleString() + "K"; };
    const kNet = (v) => `<span style="color:${v >= 0 ? "#22c55e" : "#ef4444"}">${v >= 0 ? "+" : ""}${k(v)}</span>`;
    const maxS = Math.max(1, ...d.byStrike.map((r) => Math.max(r.cBuy, r.cSell, r.pBuy, r.pSell)));
    const bar = (v, col) => `<span class="fbar" style="width:${Math.round(v / maxS * 90)}px;background:${col}"></span> ${v ? k(v) : ""}`;
    const spot = T.data ? T.data.spot : null;
    const rows = d.byStrike.filter((r) => r.cBuy + r.cSell + r.pBuy + r.pSell > 0).map((r) =>
      `<tr${spot && Math.abs(r.strike - spot) < 0.5 ? ' style="outline:1px solid #facc15"' : ""}><td><b>${r.strike}</b></td>
       <td>${bar(r.cBuy, "#22c55e")}</td><td>${bar(r.cSell, "#ef4444")}</td><td>${bar(r.pBuy, "#ef4444")}</td><td>${bar(r.pSell, "#22c55e")}</td>
       <td>${kNet(r.cBuy + r.pSell - r.pBuy - r.cSell)}</td></tr>`).join("");
    const big = d.big.map((b) => `<tr><td>${new Date(b.t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" })}</td>
      <td><b>${b.exp.slice(5)} ${b.strike}${b.cp}</b></td><td><span class="res ${b.side === "buy" ? "held" : b.side === "sell" ? "broke" : "nodata"}"${b.basis === "tick" ? ' title="Quote was lagging (price far outside bid/ask), so the side is from the tick test: above the previous trade = bought, below = sold. Less certain." style="opacity:.7"' : ""}>${b.side === "buy" ? "BOUGHT" : b.side === "sell" ? "SOLD" : "MID"}${b.basis === "tick" ? " ~" : ""}</span></td>
      <td>${b.qty.toLocaleString()}</td><td>${f2(b.price)} <span class="dim">(${f2(b.bid)} × ${f2(b.ask)})</span></td><td><b>${k(b.premium)}</b></td>
      <td><button class="cp" data-cp="${b.tos}">Copy ${b.tos}</button></td></tr>`).join("");
    const lean = t.net >= 0 ? "bullish" : "bearish";
    $("tBody").innerHTML = `
      <div class="tcardrow" style="margin:4px 0 10px">
        <div class="tcard"><div class="k">Bullish premium (calls bought + puts sold)</div><div class="v" style="color:#22c55e">${k(t.bullish)}</div></div>
        <div class="tcard"><div class="k">Bearish premium (puts bought + calls sold)</div><div class="v" style="color:#ef4444">${k(t.bearish)}</div></div>
        <div class="tcard"><div class="k">Net lean</div><div class="v" style="color:${t.net >= 0 ? "#22c55e" : "#ef4444"}">${lean} ${k(Math.abs(t.net))}</div>
          <div class="s">Calls ${t.callBuyVol.toLocaleString()} bought / ${t.callSellVol.toLocaleString()} sold · puts ${t.putBuyVol.toLocaleString()} bought / ${t.putSellVol.toLocaleString()} sold</div></div>
      </div>
      <div class="pform"><span class="dim">${d.status === "live" ? "● streaming" : "○ " + (d.msg || d.status)} · watching ${d.watched} contracts (nearest ${d.exps || 3} expirations, ±${d.perSide || 16} strikes) since
        ${new Date(d.since * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })} · updated ${d.updated}</span></div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px">
        <div><h4 style="margin:6px 0">Premium by strike</h4><table class="ttbl"><thead><tr><th>Strike</th><th>Calls bought</th><th>Calls sold</th><th>Puts bought</th><th>Puts sold</th><th>Net</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="6" class="dim">No trades seen yet.</td></tr>'}</tbody></table></div>
        <div><h4 style="margin:6px 0">Large trades</h4><table class="ttbl"><thead><tr><th>Time</th><th>Contract</th><th>Side</th><th>Qty</th><th>Price (bid × ask)</th><th>Premium</th><th></th></tr></thead>
          <tbody>${big || '<tr><td colspan="7" class="dim">None yet (≥ $50K premium or ≥ 500 contracts).</td></tr>'}</tbody></table></div>
      </div>
      <div class="dim" style="margin-top:8px">Estimate from ${BRK}'s live option quotes: new volume printed at/near the ask counts as bought, at/near the bid as sold.
        It only covers what this dashboard has watched since it started, and it can't tell opening from closing trades (that shows in tomorrow's open interest, below).
        Not the same as a full flow feed like Bullflow's.</div>
      ${oiChangeHtml()}`;
  }

  // ======================= ⑥ level log =======================
  const LL = { data: null, err: null };
  async function loadLevelLog() {
    try {
      const r = await fetch(`/api/levellog?${new URLSearchParams({ symbol, days: $("days").value })}`); const d = await r.json();
      if (!r.ok || d.error) throw new Error(d.error || r.statusText);
      LL.data = d; LL.err = null;
    } catch (e) { LL.err = e.message; }
    if (T.tab === "levels") renderLevels();
  }
  function renderLevels() {
    if (LL.err) { $("tBody").innerHTML = `<div class="warn">${LL.err}</div>`; return; }
    const d = LL.data;
    if (!d) { $("tBody").innerHTML = `<div class="dim">Loading level log…</div>`; return; }
    const names = { wall: "Put / call walls", flip: "GEX flip", gex: "Top GEX levels", em: "Expected-move bands", pd: "PDH / PDL" };
    const pct = (v) => (v == null ? "–" : Math.round(v * 100) + "%");
    const st = d.stats.map((a) => `<tr><td><b>${names[a.kind] || a.kind}</b></td><td>${a.levels}</td><td>${pct(a.touchRate)}</td>
      <td>${a.held}</td><td>${a.broke}</td><td><b>${pct(a.holdRate)}</b></td><td>${a.medianBounce == null ? "–" : a.medianBounce + "%"}</td></tr>`).join("");
    const done = d.days.filter((x) => !x.inProgress).length;
    const days = d.days.map((day, i) => `<details class="daybox" ${i === 0 ? "open" : ""}><summary><b>${day.date}</b>${day.notStarted ? " (today, before the open)" : day.inProgress ? " (today, so far)" : ""} ·
        ${day.results.filter((r) => r.result === "held").length} held · ${day.results.filter((r) => r.result === "broke").length} broke ·
        ${day.results.filter((r) => r.result === "untouched").length} untouched</summary>
      <table class="ttbl"><thead><tr><th>Level</th><th>Price</th><th>Test</th><th>First touch</th><th>Result</th><th>Bounce (30 min)</th></tr></thead><tbody>
      ${day.results.map((r) => `<tr><td>${r.name}</td><td>${f2(r.price)}</td><td>${r.test || (r.priceWas ? "stayed " + r.priceWas : "")}</td>
        <td>${r.touchTime ? new Date(r.touchTime * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : ""}</td>
        <td><span class="res ${(r.result || "").replace(" ", "")}">${r.result}</span></td><td>${r.bounce != null ? r.bounce + "%" : ""}</td></tr>`).join("")}
      </tbody></table></details>`).join("");
    $("tBody").innerHTML = `
      <h4 style="margin:6px 0">How the levels behaved ${d.demo ? "(sample data)" : `(last ${done} completed day${done === 1 ? "" : "s"})`}</h4>
      <table class="ttbl"><thead><tr><th>Level type</th><th>Levels</th><th>Touched</th><th>Held</th><th>Broke</th><th>Hold rate</th><th>Median bounce</th></tr></thead>
        <tbody>${st || '<tr><td colspan="7" class="dim">No completed days yet.</td></tr>'}</tbody></table>
      <div class="dim" style="margin:6px 0 10px">The dashboard saves each morning's first levels. A level "held" if price touched it and no later 5-minute bar closed more than 0.10% beyond it.
        Bounce = biggest move away from the level within 30 minutes of the first touch. It builds up from the days the dashboard runs; Schwab keeps about 10 days of 5-minute bars to check them.</div>
      ${days || '<div class="dim">No saved days yet. Run the dashboard before the open and the log starts today.</div>'}`;
  }

  // ======================= shell =======================
  // true while you're typing in / choosing from a control in the tab: the auto refresh then waits
  function busyInput() {
    const a = document.activeElement;
    return !!(a && $("tBody").contains(a) && ["INPUT", "SELECT", "TEXTAREA"].includes(a.tagName));
  }
  window.tradeBusyInput = busyInput;
  window.tradeRerender = () => { if (!busyInput()) render(); };
  // the tab is rebuilt on every refresh: keep which sections you opened and where you scrolled
  const keyOf = (el) => (el.dataset.k || (el.querySelector("summary") || {}).textContent || "").trim().slice(0, 80);
  function render() {
    if (!T.data) return;
    const opened = {};
    $("tBody").querySelectorAll("details").forEach((el) => { opened[keyOf(el)] = el.open; });
    const sc = [document.scrollingElement, $("trade")].filter(Boolean).map((el) => [el, el.scrollTop]);
    renderInner();
    $("tBody").querySelectorAll("details").forEach((el) => { const k = keyOf(el); if (k in opened) el.open = opened[k]; });
    sc.forEach(([el, y]) => { el.scrollTop = y; });
  }
  function renderInner() {
    renderCards();
    document.querySelectorAll("#tTabs button").forEach((b) => b.classList.toggle("active", b.dataset.t === T.tab));
    window.TRADE_TAB = T.tab;
    if (T.tab === "planner") renderPlanner();
    else if (T.tab === "spreads") renderSpreads();
    else if (T.tab === "positions") renderPositions();
    else if (T.tab === "flow") renderFlow();
    else if (T.tab === "levels") renderLevels();
    else if (T.tab === "edge") { if (window.edgeRender) window.edgeRender(); }
    else if (window.TAB_EXT && window.TAB_EXT[T.tab]) window.TAB_EXT[T.tab].render();
    else renderChain();
  }
  async function load() {
    $("tStatus").textContent = "updating…";
    try {
      const r = await fetch(`/api/trade?${new URLSearchParams({ symbol, days: $("days").value, dealer: $("dmodel").value })}`);
      const d = await r.json();
      if (!r.ok || d.error) throw new Error(d.error || r.statusText);
      if (!d.expirations.length) throw new Error("no expirations returned");
      const symChanged = !T.data || T.data.gex.symbol !== d.gex.symbol;
      T.data = d;
      window.TRADE_DATA = d;
      if (symChanged) { P.entry = null; P.exps = null; P.userEntry = P.userTarget = P.userStop = false; S.exp = null; C.exp = null; C.scrolled = false; }
      else if (!P.userEntry) P.entry = d.spot;
      if (T.pending) {   // a plan from the Game plan panel ("Plan this")
        const q = T.pending; T.pending = null;
        P.dir = q.dir; P.entry = +q.entry; P.target = +q.target; P.stop = +q.stop; P.userEntry = P.userTarget = P.userStop = true;
        T.tab = "planner"; savePlanner();
      }
      // keep the planner's focus while typing
      if (!busyInput()) render(); else renderCards();
      $("tStatus").textContent = `${d.gex.symbol} · updated ${d.updated}`;
    } catch (e) { $("tStatus").textContent = "Could not load: " + e.message; }
  }
  async function tabData() {   // data for tabs that have their own source
    clearInterval(FL.timer);
    if (T.tab === "positions") { await loadPositions(); }
    if (T.tab === "flow") { await loadFlow(); FL.timer = setInterval(loadFlow, 5000); }
    if (T.tab === "levels") { await loadLevelLog(); }
    if (T.tab === "edge" && window.edgeLoad) { await window.edgeLoad(); }
    const ext = window.TAB_EXT && window.TAB_EXT[T.tab];
    if (ext) {
      const tab = T.tab;
      await ext.load();
      if (ext.every) FL.timer = setInterval(async () => { if (T.tab !== tab) return; await ext.load(); if (T.tab === tab && !busyInput()) render(); }, ext.every * 1000);
    }
  }
  // delegated, so tabs added later by other scripts (extras.js) work too
  $("tTabs").addEventListener("click", async (ev) => {
    const b = ev.target.closest("button[data-t]");
    if (!b) return;
    T.tab = b.dataset.t; store.set("tradeTab", T.tab); render(); await tabData(); render();
  });
  $("tBody").addEventListener("click", (ev) => {
    const el = ev.target.closest("[data-cp]");
    if (el) copy(el.dataset.cp, el.dataset.what);
  });
  window.tradeOpen = async () => {
    await load(); clearInterval(T.timer);
    const every = +$("every").value;            // "Manual" (0) = no auto refresh here either
    if (every > 0) T.timer = setInterval(async () => { await load(); if (T.tab === "positions") { await loadPositions(); if (!busyInput()) render(); } }, Math.max(15, every) * 1000);
    await tabData(); render();
  };
  // open the Trade planner prefilled from the Game plan
  window.tradePlan = async (q) => {
    if (!q || !["call", "put"].includes(q.dir) || ![q.entry, q.target, q.stop].every((x) => Number.isFinite(+x))) return;
    T.pending = q; T.tab = "planner"; store.set("tradeTab", "planner");
    if (document.body.classList.contains("trademode")) { await load(); await tabData(); render(); }
    else setMode("trade");
  };
  window.tradeGo = async (tab) => {
    T.tab = tab; store.set("tradeTab", tab);
    if (document.body.classList.contains("trademode")) { render(); await tabData(); render(); }
    else setMode("trade");
  };
  window.tradeClose = () => { clearInterval(T.timer); clearInterval(FL.timer); if (window.edgeStop) window.edgeStop(); };
  window.tradeSymbolChanged = async () => {
    LL.data = null; FL.data = null; if (window.edgeReset) window.edgeReset();
    Object.values(window.TAB_EXT || {}).forEach((x) => x.reset && x.reset());
    if (document.body.classList.contains("trademode")) { await load(); await tabData(); render(); }
  };
})();
