// 🎯 Opportunities: the watchlist scanner's ranked option trades, plus alerts when a new one qualifies.
"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const st = (k, d) => { try { const v = localStorage.getItem("opps." + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } };
  const put = (k, v) => { try { localStorage.setItem("opps." + k, JSON.stringify(v)); } catch (e) { /* private mode */ } };
  const money = (v) => v == null ? "–" : "$" + (+v).toFixed(2);
  const pct = (v) => v == null ? "–" : Math.round(v * 100) + "%";
  const md = (iso) => { if (!iso) return ""; const [y, m, d] = iso.split("-"); return new Date(+y, +m - 1, +d).toLocaleDateString([], { month: "short", day: "numeric" }); };

  const css = `
  #oppBtn { font-weight: 700; }
  #oppBtn.has { color: #fde047; border-color: #a16207; }
  #oppView { display: none; position: fixed; inset: 0; z-index: 45; background: var(--bg); overflow: auto; padding: 12px 14px 40px; }
  #oppView.open { display: block; }
  .op-head { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 8px; }
  .op-head h2 { margin: 0; font-size: 18px; }
  .op-mkt { border: 1px solid var(--line); border-radius: 8px; padding: 7px 10px; margin: 6px 0 12px; font-size: 13px; color: #cbd5e1; background: #111520; }
  .op-card { border: 1px solid #1f3b2c; background: linear-gradient(180deg, #0f1a14, #101620); border-radius: 12px; padding: 12px 14px; margin: 10px 0; }
  .op-card.rank1 { border-color: #22c55e; box-shadow: 0 0 0 1px #14532d inset; }
  .op-line { font-size: 17px; font-weight: 800; letter-spacing: .1px; line-height: 1.45; }
  .op-line .call { color: #4ade80; } .op-line .put { color: #f87171; }
  .op-line .op-sep { color: #64748b; font-weight: 400; margin: 0 5px; background: none; }
  .op-sub { display: flex; gap: 14px; flex-wrap: wrap; margin-top: 6px; font-size: 12.5px; color: #aab3c2; }
  .op-sub b { color: #e2e8f0; font-weight: 600; }
  .op-why { margin-top: 6px; font-size: 12.5px; color: #cbd5e1; }
  .op-tag { display: inline-block; padding: 1px 7px; border-radius: 5px; font-size: 11px; margin-right: 4px; background: #1e293b; color: #cbd5e1; }
  .op-tag.g { background: #14532d; color: #bbf7d0; } .op-tag.w { background: #3b2a10; color: #fcd34d; } .op-tag.r { background: #3f1d1d; color: #fecaca; }
  .op-rank { display: inline-flex; width: 24px; height: 24px; border-radius: 50%; align-items: center; justify-content: center; background: #14532d; color: #bbf7d0; font-size: 12px; margin-right: 8px; vertical-align: 2px; }
  .op-prob { float: right; text-align: right; }
  .op-prob .v { font-size: 22px; font-weight: 800; color: #4ade80; line-height: 1; }
  .op-prob .v.mid { color: #fbbf24; } .op-prob .v.low { color: #94a3b8; }
  .op-prob .s { font-size: 11px; color: var(--muted); }
  .op-set { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: 12.5px; color: #aab3c2; }
  .op-set input { width: 58px; background: #0b0d11; color: var(--text); border: 1px solid var(--line); border-radius: 5px; padding: 3px 5px; }
  .op-empty { border: 1px dashed var(--line); border-radius: 10px; padding: 16px; color: #cbd5e1; margin: 10px 0; line-height: 1.5; }
  .op-tbl td.l, .op-tbl th.l { text-align: left; white-space: normal; }
  #oppToast { display: none; position: fixed; right: 16px; bottom: 16px; z-index: 70; max-width: 420px; background: #0f1a14; border: 1px solid #22c55e;
    border-radius: 10px; padding: 12px 14px; box-shadow: 0 10px 30px rgba(0,0,0,.6); color: #e2e8f0; cursor: pointer; }
  #oppToast b { color: #4ade80; }
  @media (max-width: 700px) { .op-line { font-size: 15px; } .op-prob { float: none; margin-bottom: 4px; } }
  `;
  const s_ = document.createElement("style"); s_.textContent = css; document.head.appendChild(s_);

  // ---- button + view + toast
  const header = $("status") ? $("status").parentElement : document.body;
  const btn = document.createElement("button");
  btn.id = "oppBtn"; btn.textContent = "🎯 Opportunities"; btn.title = "Your watchlist scanned for the strongest option trades";
  const after = $("tradeBtn");
  if (after && after.parentElement === header) after.after(btn); else header.prepend(btn);
  const view = document.createElement("div"); view.id = "oppView"; document.body.appendChild(view);
  const toast = document.createElement("div"); toast.id = "oppToast"; document.body.appendChild(toast);
  toast.onclick = () => { toast.style.display = "none"; openView(); };

  const S = { data: null, err: null, timer: null, poll: null, alerts: st("alerts", true), desk: st("desk", false),
    dirty: false, filled: false, open: {}, msg: "" };

  function tradeLine(x) {
    const c = x.contract || {}, p = x.plan || {};
    const sep = '<span class="op-sep">–</span>';
    return `${esc(x.symbol)}${sep}<span class="${x.dir === "CALL" ? "call" : "put"}">BUY ${x.dir}</span>${sep}$${(+c.strike).toString()} Strike${sep}${esc(md(c.exp))} Exp${sep}Entry ${money(p.entry)}${sep}Targets ${money(p.t1)} / ${money(p.t2)}${sep}Stop ${money(p.stop)}`;
  }
  function recordText(r, type) {
    if (!r || !r.n) return type === "day" ? "no track record yet (builds from the days the dashboard runs)" : "no past trades";
    return `${pct(r.win)} of ${r.n} past trades, avg ${r.exp >= 0 ? "+" : ""}${(+r.exp).toFixed(2)}R`;
  }
  function card(x, i) {
    const r = x.record || {}, u = x.under || {}, c = x.contract || {};
    const tags = [
      `<span class="op-tag ${x.type === "day" ? "w" : "g"}">${x.type === "day" ? "Day trade" : `Swing · up to ${x.hold} days`}</span>`,
      `<span class="op-tag">${esc(x.setup)}</span>`,
      x.aligned === true ? '<span class="op-tag g">with the market</span>' : x.aligned === false ? '<span class="op-tag r">against the market</span>' : "",
      x.flow && x.flow.agrees ? `<span class="op-tag g">options flow agrees (C/P ${x.flow.ratio})</span>` : "",
      x.mover ? `<span class="op-tag w">📈 today's ${esc(x.mover.why.join(", "))}${x.mover.pct != null ? ` (${x.mover.pct > 0 ? "+" : ""}${x.mover.pct}%)` : ""}${x.mover.added ? ", not on your watchlist" : ""}</span>` : "",
    ].join("");
    const warns = (x.warnings || []).map((w) => `<span class="op-tag r">⚠ ${esc(w)}</span>`).join("");
    return `<div class="op-card ${i === 0 ? "rank1" : ""}">
      <div class="op-prob"><div class="v ${x.prob >= 0.6 ? "" : x.prob >= 0.5 ? "mid" : "low"}">${pct(x.prob)}</div><div class="s">est. win probability</div></div>
      <div class="op-line"><span class="op-rank">${i + 1}</span>${tradeLine(x)}</div>
      <div style="margin-top:5px">${tags}${warns}</div>
      <div class="op-sub">
        <span>Stock: <b>${money(u.price)}</b> → targets <b>${money(u.t1)} / ${money(u.t2)}</b>, stop <b>${money(u.stop)}</b></span>
        <span>Track record: <b>${esc(recordText(r, x.type))}</b>${r.scope && x.type === "day" ? ` (${esc(r.scope)})` : ""}</span>
        <span>Market odds: <b>${pct(x.marketOdds)}</b></span>
        <span>Per $1 risked: <b>${x.ev != null ? (x.ev >= 0 ? "+" : "") + "$" + x.ev.toFixed(2) : "–"}</b></span>
      </div>
      <div class="op-sub">
        <span>Contract: <b>${esc(c.tos || c.symbol || "")}</b> · bid ${money(c.bid)} / ask ${money(c.ask)} · delta ${c.delta != null ? Math.abs(c.delta).toFixed(2) : "–"} · IV ${c.iv ?? "–"}% · OI ${c.oi != null ? (+c.oi).toLocaleString() : "–"}</span>
        ${c.tos ? `<button data-opcopy="${esc(c.tos)}">Copy ${esc(c.tos)}</button>` : ""}
      </div>
      <div class="op-why">Why: ${esc(x.why)}. Take half at Target 1, the rest at Target 2; exit everything at the stop${x.type === "day" ? " and by the close" : ` or after ${x.hold} trading days`}. Close before expiration (no shares).</div>
    </div>`;
  }
  // The view = a fixed top bar (built once, so typing in the filters isn't undone by the 15-second refresh)
  // + a results area that refreshes.
  function shell() {
    if ($("opBody")) return;
    view.innerHTML = `
      <div class="op-head"><h2>🎯 Opportunities</h2><span class="xdim" id="opWl"></span>
        <span style="flex:1"></span>
        <label class="op-set" title="Load your thinkorswim watchlist export (.csv)"><button id="opLoad">Load watchlist (.csv)</button>
          <input type="file" id="opFile" accept=".csv,.txt,text/csv" style="display:none"></label>
        <button id="opScan">↻ Scan now</button>
        <label class="op-set"><input type="checkbox" id="opAlerts" style="width:auto"> Alerts</label>
        <button id="opDesk" title="Also show a Windows notification (works while this page is open, even in the background)">Enable desktop alerts</button>
        <button id="opClose">✕ Close</button></div>
      <div class="op-set">Show trades with est. win probability ≥ <input id="opMin" type="number" min="0" max="99" step="5">%,
        at least <input id="opN" type="number" min="1" max="500"> past trades, average result ≥ <input id="opExp" type="number" step="0.05">R
        <label style="margin-left:6px"><input type="checkbox" id="opDay" style="width:auto"> day trades</label>
        <label style="margin-left:6px${(window.BROKER || {}).id === "tastytrade" ? ";display:none" : ""}" title="Also scan the day's top 10 gainers, losers and volume leaders of the S&P 500 and Nasdaq (Schwab movers)"><input type="checkbox" id="opMov" style="width:auto"> + today's top movers</label>
        <button id="opSave">Apply</button> <span id="opDirty" class="xdim"></span>
        <span class="xdim" id="opWhen"></span></div>
      <div id="opMsg"></div>
      <div id="opBody"></div>`;
    $("opClose").onclick = closeView;
    $("opScan").onclick = async () => { $("opScan").disabled = true; await post("/api/opps/scan", { kinds: ["swing", "day"] }); };
    $("opSave").onclick = async () => {
      S.dirty = false;
      await post("/api/opps/settings", { minProb: (+$("opMin").value || 0) / 100, minTrades: +$("opN").value, minExp: +$("opExp").value, dayScan: $("opDay").checked, movers: $("opMov").checked });
      fillSettings(true);
      $("opDirty").textContent = "applied ✓"; setTimeout(() => { if (!S.dirty) $("opDirty").textContent = ""; }, 2000);
    };
    ["opMin", "opN", "opExp", "opDay", "opMov"].forEach((id) => $(id).addEventListener("input", () => { S.dirty = true; $("opDirty").textContent = "not applied yet"; }));
    ["opMin", "opN", "opExp"].forEach((id) => $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") $("opSave").click(); }));
    $("opAlerts").checked = S.alerts;
    $("opAlerts").onchange = (e) => { S.alerts = e.target.checked; put("alerts", S.alerts); };
    $("opDesk").textContent = S.desk && window.Notification && Notification.permission === "granted" ? "Desktop alerts on" : "Enable desktop alerts";
    $("opDesk").onclick = async () => {
      if (!window.Notification) { $("opDesk").textContent = "Not supported here"; return; }
      const p = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
      S.desk = p === "granted"; put("desk", S.desk);
      $("opDesk").textContent = S.desk ? "Desktop alerts on" : "Blocked by the browser";
    };
    $("opLoad").onclick = () => $("opFile").click();
    $("opFile").onchange = async (e) => {
      const f = e.target.files && e.target.files[0]; if (!f) return;
      const text = await f.text(); e.target.value = "";
      try {
        const r = await fetch("/api/opps/watchlist", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
        const d = await r.json();
        if (!r.ok) throw new Error(d.error || r.statusText);
        S.data = d; S.msg = `Loaded ${d.saved} symbols from ${f.name}. Scanning them now (the first scan downloads their history, about 2 minutes for ~200 symbols).`;
      } catch (err) { S.msg = "Couldn't load that file: " + err.message; }
      render();
    };
    S.filled = false;
  }
  function fillSettings(force) {
    const s = (S.data || {}).settings; if (!s) return;
    const editing = view.contains(document.activeElement) && ["opMin", "opN", "opExp"].includes(document.activeElement.id);
    if (!force && (S.dirty || editing || S.filled)) return;     // never overwrite what you're typing
    $("opMin").value = Math.round((s.minProb || 0) * 100); $("opN").value = s.minTrades; $("opExp").value = s.minExp; $("opDay").checked = !!s.dayScan; $("opMov").checked = !!s.movers;
    S.filled = true;
  }
  function render() {
    shell();
    const d = S.data;
    if (!d) { $("opBody").innerHTML = `<div class="xdim">${S.err ? "Could not load: " + esc(S.err) : "Loading…"}</div>`; return; }
    fillSettings(false);
    const s = d.settings || {};
    const m = d.market || {};
    const mtxt = m.trend === "up" ? "SPY is in an uptrend (above its 50 and 200-day averages): calls get priority." :
      m.trend === "down" ? "SPY is in a downtrend (below its 50 and 200-day averages): puts get priority, size down." :
      m.trend === "mixed" ? "SPY is between its 50 and 200-day averages: mixed market, be selective." : "Market trend unknown.";
    const busy = d.state === "running";
    const top = d.top || [], more = d.more || [], watch = d.watching || [];
    const wl = d.watchlist || {};
    const rec = d.record || {};
    $("opWl").innerHTML = wl.file ? `watchlist <b>${esc(wl.file)}</b> · ${wl.count} symbols${d.demo ? " · SAMPLE DATA" : ""}`
      : `<span style="color:#fbbf24">No watchlist file found, using a default list of ${wl.count || 12}. Click "Load watchlist (.csv)" and pick your thinkorswim export.</span>${d.demo ? " · SAMPLE DATA" : ""}`;
    $("opScan").disabled = busy; $("opScan").textContent = busy ? "Scanning…" : "↻ Scan now";
    $("opWhen").textContent = busy ? d.progress : `swing scan ${d.swingAsOf || "–"}${d.signalDay ? ` (signals from the ${md(d.signalDay)} close)` : ""} · day-trade scan ${d.dayAsOf || "–"}`;
    $("opMsg").innerHTML = (S.msg ? `<div class="op-mkt" style="border-color:#16a34a">${esc(S.msg)}</div>` : "") + (d.error ? `<div class="xneg" style="margin:6px 0">Last scan failed: ${esc(d.error)}</div>` : "");
    const empty = `<div class="op-empty">${busy ? "Scanning… " + esc(d.progress) : `No trade meets your filters right now (est. win probability ≥ ${pct(s.minProb)}, ${s.minTrades}+ past trades, average result ≥ ${(+s.minExp).toFixed(2)}R).
      That's normal: strong setups are rare and the scanner won't pad the list. The closest candidates are under "Watching" below with the reason each one missed.`}</div>`;
    const wrows = watch.map((x) => `<tr><td class="l"><b>${esc(x.symbol)}</b>${x.mover ? ` <span class="op-tag w" title="One of today's top movers${x.mover.added ? ", added from outside your watchlist" : ""}">mover${x.mover.added ? " +" : ""}</span>` : ""}</td><td class="l">${x.dir}</td><td class="l">${esc(x.setup)}</td><td class="l">${x.type === "day" ? "Day" : "Swing"}</td>
      <td>${pct(x.prob)}</td><td>${x.record && x.record.n ? `${pct(x.record.win)} of ${x.record.n}` : "–"}</td><td class="l">${esc(x.reason || "")}</td></tr>`).join("");
    const mrows = more.map((x, i) => card(x, top.length + i)).join("");
    const skipped = (d.skipped || []);
    const keepOpen = (id, dflt) => (S.open[id] ?? dflt) ? "open" : "";
    const y = view.scrollTop;
    $("opBody").innerHTML = `
      <div class="op-mkt">${esc(mtxt)} ${d.dayNote ? esc(d.dayNote) : ""} Scanned ${d.scanned ?? "–"} symbols${d.movers ? ` (incl. ${d.movers} of today's top movers)` : ""}, ${d.candidates ?? 0} setups triggered${skipped.length ? `, ${skipped.length} skipped (thin or no data)` : ""}.
        ${rec.n ? ` Scanner's own record so far: ${pct(rec.win)} of ${rec.n} swing picks, avg ${(+rec.exp).toFixed(2)}R${rec.open ? ` (${rec.open} still open)` : ""}.` : ""}</div>
      <div class="xsec">Top trades</div>
      ${top.length ? top.map(card).join("") : empty}
      ${mrows ? `<div class="xsec">Also qualifying</div>${mrows}` : ""}
      ${watch.length ? `<details data-k="watch" ${keepOpen("watch", !top.length)}><summary class="xsec" style="cursor:pointer">Watching (${watch.length}): triggered but didn't pass the filters</summary>
        <div style="overflow-x:auto"><table class="ttbl op-tbl"><thead><tr><th class="l">Symbol</th><th class="l">Dir</th><th class="l">Setup</th><th class="l">Type</th><th>Est. win</th><th>Track record</th><th class="l">Why not shown above</th></tr></thead><tbody>${wrows}</tbody></table></div></details>` : ""}
      ${skipped.length ? `<details data-k="skip" ${keepOpen("skip", false)}><summary class="xdim" style="cursor:pointer;margin-top:10px">Skipped symbols (${skipped.length})</summary><div class="xnote">${skipped.map((x) => `${esc(x.symbol)}: ${esc(x.reason)}`).join(" · ")}</div></details>` : ""}
      <div class="xnote" style="margin-top:14px">How it works: each swing setup is backtested on that stock's own ~5 years of daily bars with the same entry (next open), stop, target and holding time.
        "Est. win probability" is the LOWER of that track record and the market odds (the chance, from the option's implied volatility, that the stock reaches Target 2 before the stop). A win = exiting at +0.3R or better.
        Option prices for the stop and targets are re-priced with time decay. Ranked by expected profit per $1 risked, scaled by how much history backs it.
        Swing scans run at start-up, 9:45 am ET, hourly during the session and after the close; day trades every 5 minutes during the session (liquid names only: ${esc((d.daySymbols || []).join(", ") || "–")}).
        Estimates, not guarantees: past results don't promise future ones, and the scanner never places orders.</div>`;
    view.querySelectorAll("details[data-k]").forEach((el) => el.addEventListener("toggle", () => { S.open[el.dataset.k] = el.open; }));
    view.scrollTop = y;
  }
  view.addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-opcopy]"); if (!b) return;
    try { await navigator.clipboard.writeText(b.dataset.opcopy); b.textContent = "Copied ✓"; } catch (e) { b.textContent = "Copy failed"; }
    setTimeout(() => (b.textContent = "Copy " + b.dataset.opcopy), 1400);
  });

  async function post(url, body) {
    try {
      const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      S.data = await r.json(); S.err = null;
    } catch (e) { S.err = e.message; }
    render(); check();
  }
  async function load() {
    try {
      const r = await fetch("/api/opps"); const d = await r.json();
      if (!r.ok || (d.error && !d.settings)) throw new Error(d.error || r.statusText);
      S.data = d; S.err = null;
    } catch (e) { S.err = e.message; }
    if (view.classList.contains("open")) render();
    check();
  }

  // ---- alerts: once per trade id
  function beep() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.18, 0.36].forEach((t, i) => { const o = ctx.createOscillator(), g = ctx.createGain(); o.frequency.value = [660, 880, 990][i]; g.gain.value = 0.12;
        o.connect(g); g.connect(ctx.destination); o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + 0.14); });
      setTimeout(() => ctx.close(), 900);
    } catch (e) { /* no audio */ }
  }
  function plain(x) {
    const c = x.contract || {}, p = x.plan || {};
    return `${x.symbol} – BUY ${x.dir} – $${c.strike} Strike – ${md(c.exp)} Exp – Entry $${(+p.entry).toFixed(2)} – Target $${(+p.t2).toFixed(2)} – Stop $${(+p.stop).toFixed(2)} – Est. win ${pct(x.prob)}`;
  }
  function check() {
    const d = S.data; if (!d) return;
    const all = [...(d.top || []), ...(d.more || [])];
    btn.classList.toggle("has", all.length > 0);
    btn.textContent = all.length ? `🎯 Opportunities (${all.length})` : "🎯 Opportunities";
    const seen = st("seen", {});
    const today = new Date().toISOString().slice(0, 10);
    for (const k of Object.keys(seen)) if (seen[k] < today) delete seen[k];   // keep ~1 day
    const fresh = all.filter((x) => x.id && !seen[x.id]);
    fresh.forEach((x) => (seen[x.id] = today));
    put("seen", seen);
    if (!fresh.length || !S.alerts) return;
    const x = fresh[0];
    toast.innerHTML = `<b>New trade${fresh.length > 1 ? `s (${fresh.length})` : ""}</b><br>${esc(plain(x))}<div class="xdim" style="margin-top:4px">Click to open Opportunities</div>`;
    toast.style.display = "block";
    clearTimeout(S.tt); S.tt = setTimeout(() => (toast.style.display = "none"), 30000);
    beep();
    if (S.desk && window.Notification && Notification.permission === "granted") {
      try { const n = new Notification("New trade: " + x.symbol + " " + x.dir, { body: plain(x), tag: x.id }); n.onclick = () => { window.focus(); openView(); }; } catch (e) { /* ignore */ }
    }
  }

  function openView() { view.classList.add("open"); render(); load(); clearInterval(S.timer); S.timer = setInterval(load, 15000); }
  function closeView() { view.classList.remove("open"); clearInterval(S.timer); S.msg = ""; S.dirty = false; S.filled = false; }
  btn.onclick = () => (view.classList.contains("open") ? closeView() : openView());
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && view.classList.contains("open")) closeView(); });
  load();
  S.poll = setInterval(() => { if (!view.classList.contains("open")) load(); }, 60000);
})();
