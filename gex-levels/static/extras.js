// Futures levels (toolbar), daily risk guard (toolbar chip), and three Trade tabs:
// ⑧ Journal (your real fills), ⑨ Dealer greeks (gamma roll-off, vanna, charm), ⑩ IV skew (skew + term structure).
"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const BRK = (window.BROKER && window.BROKER.name) || "Schwab";   // active data source, for labels
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  // eslint-disable-next-line no-undef
  const sym = () => (typeof symbol !== "undefined" ? symbol : "QQQ");
  const days = () => ($("days") ? $("days").value : "7");
  const fmtM = (v) => v == null ? "–" : Math.abs(v) < 0.05 ? "$0.0M" : `${v >= 0 ? "+" : "-"}$${Math.abs(v) >= 100 ? Math.abs(v).toFixed(0) : Math.abs(v).toFixed(1)}M`;
  const usd = (v, sign = true) => v == null ? "–" : `${sign && v > 0 ? "+" : v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
  const pct = (v, d = 0) => v == null ? "–" : (v * 100).toFixed(d) + "%";
  const cls = (v) => v == null ? "" : v > 0 ? "xpos" : v < 0 ? "xneg" : "";
  const p2 = (v) => v == null ? "–" : (+v).toFixed(2);
  const tme = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const dte = (ts) => new Date(ts * 1000).toLocaleDateString([], { month: "numeric", day: "numeric" });
  async function getJSON(url, opts) {
    const r = await fetch(url, opts);
    let d = null;
    try { d = await r.json(); } catch (e) { throw new Error(r.statusText || "bad response"); }
    if (!r.ok || (d && d.error && !("trades" in d))) throw new Error((d && d.error) || r.statusText);
    return d;
  }
  async function copyText(text, btn) {
    let ok = false;
    try { await navigator.clipboard.writeText(text); ok = true; } catch (e) {
      const ta = document.createElement("textarea"); ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      try { ok = document.execCommand("copy"); } catch (e2) { ok = false; }
      ta.remove();
    }
    if (btn) { const t = btn.textContent; btn.textContent = ok ? "Copied ✓" : "Copy failed"; setTimeout(() => (btn.textContent = t), 1400); }
  }

  const css = `
  .xpos { color: #4ade80; } .xneg { color: #f87171; } .xdim { color: var(--muted); }
  .xcards { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 10px; margin: 4px 0 12px; }
  .xcard { border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; background: #111520; }
  .xcard .h { color: var(--muted); font-size: 12px; margin-bottom: 4px; }
  .xcard .v { font-size: 19px; font-weight: 700; }
  .xcard .s { color: #aab3c2; font-size: 12px; margin-top: 4px; line-height: 1.4; }
  .xsec { margin: 14px 0 6px; font-weight: 700; }
  .xnote { color: var(--muted); font-size: 12px; margin: 6px 0 10px; line-height: 1.45; }
  .xbar { display: inline-block; height: 8px; border-radius: 3px; vertical-align: middle; }
  .xchip { display: inline-block; padding: 1px 7px; border-radius: 5px; font-size: 11px; margin: 1px 3px 1px 0; background: #3b2a10; color: #fcd34d; white-space: nowrap; }
  .xchip.ok { background: #14532d; color: #bbf7d0; } .xchip.info { background: #1e293b; color: #cbd5e1; }
  .xrow { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin: 4px 0 10px; }
  .xtbl td.l, .xtbl th.l { text-align: left; }
  .xnoteIn { width: 180px; background: #0b0d11; color: var(--text); border: 1px solid var(--line); border-radius: 5px; padding: 3px 6px; font-size: 12px; }
  .xsvg { width: 100%; height: auto; display: block; background: #0d1017; border: 1px solid var(--line); border-radius: 8px; }
  .xgrid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 12px; }
  #riskChip { font-weight: 600; }
  #riskChip.off { color: var(--muted); } #riskChip.ok { color: #4ade80; border-color: #14532d; }
  #riskChip.warn { color: #fbbf24; border-color: #a16207; } #riskChip.hit { color: #fff; background: #991b1b; border-color: #ef4444; }
  #riskPanel { display: none; position: fixed; right: 14px; top: 46px; z-index: 25; width: 320px; background: var(--panel);
    border: 1px solid var(--line); border-radius: 10px; padding: 12px; box-shadow: 0 8px 30px rgba(0,0,0,.5); }
  #riskPanel.open { display: block; }
  #riskPanel label { display: flex; justify-content: space-between; align-items: center; margin: 7px 0; gap: 8px; }
  #riskPanel input[type=number] { width: 110px; background: #0b0d11; color: var(--text); border: 1px solid var(--line); border-radius: 5px; padding: 4px 6px; }
  #riskBanner { display: none; position: fixed; left: 50%; transform: translateX(-50%); top: 8px; z-index: 60; background: #991b1b; color: #fff;
    padding: 10px 16px; border-radius: 8px; font-weight: 600; box-shadow: 0 8px 30px rgba(0,0,0,.6); max-width: 92vw; }
  #riskBanner button { margin-left: 12px; }
  #futModal { display: none; position: fixed; inset: 0; background: rgba(0,0,0,.6); z-index: 40; align-items: center; justify-content: center; }
  #futModal.open { display: flex; }
  #futBox { width: min(1000px, 94vw); max-height: 90vh; overflow: auto; background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 14px; }
  .futSrc { border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; margin: 8px 0; background: #111520; }
  body.simple #futBtn { display: none !important; }
  `;
  const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);

  // ============================================================ toolbar: Futures button + risk chip
  const header = $("status") ? $("status").parentElement : document.body;
  const futBtn = document.createElement("button");
  futBtn.id = "futBtn"; futBtn.textContent = "Futures"; futBtn.title = "GEX levels in /ES and /NQ prices (also MES / MNQ)";
  const riskChip = document.createElement("button");
  riskChip.id = "riskChip"; riskChip.className = "off"; riskChip.textContent = "Risk: off"; riskChip.title = "Daily risk guard: max daily loss and trades";
  const anchor = $("expBtn");
  if (anchor && anchor.parentElement === header) anchor.after(futBtn); else header.appendChild(futBtn);
  const live = $("live");
  if (live) header.insertBefore(riskChip, live); else header.appendChild(riskChip);

  // ------------------------------------------------------------ Futures modal
  const fm = document.createElement("div");
  fm.id = "futModal";
  fm.innerHTML = `<div id="futBox"><div class="xrow"><b style="font-size:14px">GEX levels in futures prices</b><div class="spacer" style="flex:1"></div>
    <button id="futRefresh">↻</button><button id="futClose">✕</button></div><div id="futBody" class="xdim">Loading…</div></div>`;
  document.body.appendChild(fm);
  const FU = { data: null, timer: null };
  async function futLoad() {
    try { FU.data = await getJSON(`/api/futures?days=${encodeURIComponent(days())}`); FU.err = null; }
    catch (e) { FU.err = e.message; }
    futPaint();
  }
  function futPaint() {
    const b = $("futBody");
    if (FU.err) { b.innerHTML = `<div class="xneg">Could not load: ${esc(FU.err)}</div>`; return; }
    const d = FU.data; if (!d) return;
    const parts = d.futures.map((f) => {
      const srcs = f.sources.map((s, i) => {
        if (s.error) return `<div class="futSrc"><b>${esc(s.source)}</b> <span class="xneg">${esc(s.error)}</span></div>`;
        const oi = s.offsetInfo || {};
        const off = s.method === "basis" ? `basis ${s.offset >= 0 ? "+" : ""}${p2(s.offset)} pts` : `ratio ×${(+s.offset).toFixed(4)}`;
        const when = oi.live ? (oi.approx ? "live (regular hours not seen yet: approximate)" : "live") : `saved at ${dte(oi.t)} ${tme(oi.t)}`;
        const rows = (s.levels || []).map((l) => `<tr><td class="l">${esc(l.label)}</td><td>${l.source.toFixed(2)}</td><td><b>${l.price.toFixed(2)}</b></td></tr>`).join("");
        return `<div class="futSrc"><div class="xrow" style="margin:0 0 6px"><b>From ${esc(s.source)} options</b>
            <span class="xdim">${esc(s.source)} ${p2(s.srcPrice)} · ${off} (${esc(when)}) · ${s.regime === "positive" ? "positive" : "negative"} gamma ${fmtM(s.netGEX)}</span>
            <span style="flex:1"></span><button data-fcopy="${f.root}|${i}|thinkscript">Copy thinkorswim</button><button data-fcopy="${f.root}|${i}|pine">Copy TradingView</button></div>
          <table class="ttbl xtbl"><thead><tr><th class="l">Level</th><th>${esc(s.source)} price</th><th>/${f.root} price</th></tr></thead><tbody>${rows}</tbody></table></div>`;
      }).join("");
      return `<div style="margin:10px 0 16px"><div class="xrow"><b style="font-size:15px">/${f.root}</b><span>${f.price != null ? f.price.toFixed(2) : "–"}</span>
          <span class="xdim">same prices work for /${f.micro}</span></div>${f.error ? `<div class="xneg">${esc(f.error)}</div>` : ""}${srcs}</div>`;
    }).join("");
    b.innerHTML = `${d.note ? `<div class="xnote">${esc(d.note)}</div>` : ""}${parts || '<div class="xdim">No futures data.</div>'}
      <div class="xnote">Index options (SPX, NDX) are converted with the basis (futures minus index, in points); ETF options (SPY, QQQ) with the ratio.
      The index is only priced during regular hours, so the offset is measured then and saved; ${d.rth ? "right now it is live." : "outside regular hours the last saved offset is used, so pre-market levels can be off by the overnight change in the basis (usually a point or two)."}
      Rounded to the 0.25 tick. Paste a fresh script each morning. Updated ${esc(d.updated)}.</div>`;
  }
  $("futBody").addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-fcopy]"); if (!btn || !FU.data) return;
    const [root, i, kind] = btn.dataset.fcopy.split("|");
    const f = FU.data.futures.find((x) => x.root === root); const s = f && f.sources[+i];
    if (s && s[kind]) copyText(s[kind], btn);
  });
  futBtn.onclick = () => { fm.classList.add("open"); FU.data = null; $("futBody").innerHTML = '<div class="xdim">Loading…</div>'; futLoad(); clearInterval(FU.timer); FU.timer = setInterval(futLoad, 60000); };
  $("futClose").onclick = () => { fm.classList.remove("open"); clearInterval(FU.timer); };
  $("futRefresh").onclick = futLoad;
  fm.addEventListener("click", (ev) => { if (ev.target === fm) $("futClose").click(); });

  // ------------------------------------------------------------ Risk guard
  const rp = document.createElement("div");
  rp.id = "riskPanel";
  rp.innerHTML = `<b>Daily risk guard</b>
    <div class="xnote">Warns on this page when you get close to your limits. It never places or blocks orders.</div>
    <label><span>On</span><input type="checkbox" id="rgOn"></label>
    <label><span>Max daily loss ($)</span><input type="number" id="rgLoss" min="0" step="50"></label>
    <label><span>Max trades per day</span><input type="number" id="rgTrades" min="0" step="1"></label>
    <label><span>Warn at (% of limit)</span><input type="number" id="rgWarn" min="10" max="100" step="5"></label>
    <div class="xrow" style="justify-content:flex-end"><button id="rgSave">Save</button><button id="rgClose">Close</button></div>
    <div id="rgStatus" class="xnote"></div>`;
  header.appendChild(rp);
  const banner = document.createElement("div");
  banner.id = "riskBanner"; banner.innerHTML = `<span id="rbText"></span><button id="rbHide">OK</button>`;
  document.body.appendChild(banner);
  const RG = { data: null, lastLevel: null, hidden: {} };
  function beep() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.25].forEach((t) => { const o = ctx.createOscillator(), g = ctx.createGain(); o.frequency.value = 520; g.gain.value = 0.15;
        o.connect(g); g.connect(ctx.destination); o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + 0.18); });
      setTimeout(() => ctx.close(), 800);
    } catch (e) { /* no audio */ }
  }
  function riskPaint() {
    const d = RG.data; if (!d) return;
    riskChip.className = d.level;
    if (d.level === "off") riskChip.textContent = "Risk: off";
    else {
      const pl = d.dayPL == null ? "P/L –" : `Day ${usd(d.dayPL)}`;
      const lim = d.maxLoss ? ` / -$${(+d.maxLoss).toLocaleString()}` : "";
      riskChip.textContent = `${d.level === "hit" ? "⛔ " : d.level === "warn" ? "⚠ " : ""}${pl}${lim} · ${d.trades}${d.maxTrades ? "/" + d.maxTrades : ""} trades`;
    }
    riskChip.title = (d.msgs || []).join("\n") || `Daily risk guard. Day P/L from ${d.plSource || BRK}.`;
    const key = `${d.day}|${d.level}|${(d.msgs || []).join("|")}`;
    if (d.level === "hit" && !RG.hidden[key]) {
      $("rbText").textContent = (d.msgs || []).join(" ");
      banner.style.display = "block";
      if (RG.lastLevel !== "hit") beep();
      banner.dataset.key = key;
    } else if (d.level !== "hit") banner.style.display = "none";
    if (d.level === "warn" && RG.lastLevel !== "warn" && RG.lastLevel !== "hit" && RG.lastLevel !== null) beep();
    RG.lastLevel = d.level;
    $("rgStatus").innerHTML = d.level === "off" ? "Off." :
      `${esc((d.msgs || []).join(" ") || "Within limits.")}<br>Day P/L: ${usd(d.dayPL)} (${esc(d.plSource || "")}) · trades today: ${d.trades}` +
      (d.journalError ? `<br><span class="xneg">Trade count unavailable: ${esc(d.journalError)}</span>` : "");
  }
  async function riskLoad() {
    try { RG.data = await getJSON("/api/risk"); riskPaint(); } catch (e) { riskChip.title = "Risk guard: " + e.message; }
  }
  function fillPanel() {
    const d = RG.data || {};
    $("rgOn").checked = !!d.enabled; $("rgLoss").value = d.maxLoss ?? 500; $("rgTrades").value = d.maxTrades ?? 5; $("rgWarn").value = d.warnPct ?? 80;
  }
  riskChip.onclick = (e) => {
    e.stopPropagation();
    if (rp.classList.contains("open")) { rp.classList.remove("open"); return; }
    fillPanel();
    const r = riskChip.getBoundingClientRect();            // open just below the chip, never on top of it
    rp.style.top = Math.round(r.bottom + 6) + "px";
    const w = 320;                                           // keep it fully on screen
    rp.style.right = "auto";
    rp.style.left = Math.round(Math.min(Math.max(8, r.right - w), window.innerWidth - w - 8)) + "px";
    rp.classList.add("open");
  };
  document.addEventListener("click", (e) => { if (rp.classList.contains("open") && !rp.contains(e.target) && e.target !== riskChip) rp.classList.remove("open"); });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    rp.classList.remove("open");
    if (fm.classList.contains("open")) $("futClose").click();
  });
  $("rgClose").onclick = () => rp.classList.remove("open");
  $("rbHide").onclick = () => { RG.hidden[banner.dataset.key] = true; banner.style.display = "none"; };
  $("rgSave").onclick = async () => {
    try {
      RG.data = await getJSON("/api/risk", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: $("rgOn").checked, maxLoss: +$("rgLoss").value, maxTrades: +$("rgTrades").value, warnPct: +$("rgWarn").value }) });
      riskPaint(); rp.classList.remove("open");
    } catch (e) { $("rgStatus").textContent = "Could not save: " + e.message; }
  };
  riskLoad();
  setInterval(riskLoad, 30000);

  // ------------------------------------------------------------ data source label next to LIVE
  const liveEl = $("live"), gs = $("gsrc");
  if (liveEl && window.BROKER) liveEl.insertAdjacentHTML("afterend", `<div class="status" id="srcBadge" title="Data source, set by &quot;source&quot; in config.json">${window.BROKER.demo ? "Demo data" : "Data: " + esc(BRK)}</div>`);
  if (gs && gs.options[0]) gs.options[0].text = "Gamma: " + BRK;

  // ------------------------------------------------------------ Schwab login: expired / expiring soon
  const lb = document.createElement("div");
  lb.id = "loginBar";
  lb.style.cssText = "display:none;margin:6px 14px;padding:8px 12px;border-radius:8px;font-size:13px;line-height:1.45";
  const after_ = $("err");
  if (after_ && after_.parentElement) after_.parentElement.insertBefore(lb, after_); else document.body.prepend(lb);
  const LG = { last: null };
  async function loginLoad() {
    let d;
    try { const r = await fetch("/api/login"); d = await r.json(); } catch (e) { return; }
    if (d.demo || (d.source && d.source !== "schwab")) { lb.style.display = "none"; return; }   // the login banner is Schwab-only
    const btn = (t) => ` <button id="lgBtn" style="margin-left:8px">${t}</button>`;
    let html = "", bg = "";
    if (d.state === "running") {
      bg = "#3b2a10"; html = `<b>Schwab login needed.</b> A Schwab login page opened in your browser: log in and approve, then on the 127.0.0.1 warning click Advanced → Continue. The dashboard reconnects by itself.${btn("Open the login page again")}`;
    } else if (d.state === "failed") {
      bg = "#3f1d1d"; html = `<b>Schwab login didn't finish</b> (${esc(d.msg)}).${btn("Log in to Schwab")}`;
    } else if (d.state === "ok" && LG.last === "running") {
      bg = "#14532d"; html = "<b>Reconnected to Schwab.</b> New login saved.";
      setTimeout(() => { if (LG.last === "ok") lb.style.display = "none"; }, 8000);
    } else if (d.expiresInHours != null && d.expiresInHours <= 12) {
      bg = "#3b2a10";
      html = d.expiresInHours > 0 ? `<b>Your Schwab login expires in about ${d.expiresInHours < 1 ? Math.max(1, Math.round(d.expiresInHours * 60)) + " minutes" : Math.round(d.expiresInHours) + " hours"}</b> (Schwab requires a new login every 7 days). Log in now to avoid an interruption.${btn("Log in now")}`
        : `<b>Your Schwab login is past its 7 days</b> and may stop working any moment.${btn("Log in now")}`;
    }
    LG.last = d.state;
    lb.style.display = html ? "block" : "none";
    lb.style.background = bg; lb.style.color = "#f1f5f9"; lb.style.border = "1px solid #475569";
    lb.innerHTML = html;
    const b = $("lgBtn");
    if (b) b.onclick = async () => { b.disabled = true; b.textContent = "Opening…"; try { await fetch("/api/login", { method: "POST" }); } catch (e) { /* retry later */ } loginLoad(); };
  }
  loginLoad();
  setInterval(loginLoad, 30000);

  // ============================================================ Trade tabs
  const tabs = $("tTabs");
  if (tabs) {
    tabs.insertAdjacentHTML("beforeend", ` <button data-t="journal" title="Your real trades from ${BRK} with the conditions at entry">⑧ Journal</button>
      <button data-t="greeks" title="Gamma expiring, vanna and charm: dealer hedging that isn't about price moves">⑨ Dealer greeks</button>
      <button data-t="iv" title="IV skew and term structure">⑩ IV skew</button>`);
  }
  const TAB_EXT = window.TAB_EXT = window.TAB_EXT || {};

  // ------------------------------------------------------------ ⑧ Journal
  const J = { data: null, err: null, range: "30", busy: false };
  async function jLoad(force) {
    if (J.busy) return; J.busy = true;
    try { J.data = await getJSON(`/api/journal?range=${J.range}${force ? "&refresh=1" : ""}`); J.err = null; }
    catch (e) { J.err = e.message; }
    J.busy = false;
  }
  function statRow(r, label) {
    if (!r) return "";
    return `<tr><td class="l">${esc(label ?? r.key)}</td><td>${r.n}</td><td class="${cls(r.pl)}">${usd(r.pl)}</td><td>${pct(r.winRate)}</td>
      <td class="xpos">${usd(r.avgWin)}</td><td class="xneg">${usd(r.avgLoss)}</td><td class="${cls(r.expectancy)}"><b>${usd(r.expectancy)}</b></td></tr>`;
  }
  const statHead = `<thead><tr><th class="l"></th><th>Trades</th><th>P/L</th><th>Win rate</th><th>Avg win</th><th>Avg loss</th><th>Per trade</th></tr></thead>`;
  function contractName(t) {
    if (t.type !== "OPTION") return t.symbol;
    const e = t.exp ? t.exp.slice(5).replace("-", "/") : "";
    return `${t.underlying} ${e} ${t.strike != null ? (+t.strike).toString() : ""}${t.cp || ""}`;
  }
  function jPaint() {
    const b = $("tBody");
    if (J.err) { b.innerHTML = `<div class="xneg">Could not load the journal: ${esc(J.err)}</div>`; return; }
    const d = J.data;
    if (!d) { b.innerHTML = `<div class="xdim">Loading your trades from ${BRK}…</div>`; return; }
    const s = d.stats || {}, a = s.all;
    const rf = s.followedRules;
    const flagged = (d.trades || []).filter((t) => (t.flags || []).some((f) => f !== "No dashboard setup"));
    const fsum = flagged.length ? flagged.reduce((x, t) => x + t.pl, 0) : null;
    const cards = `<div class="xcards">
      <div class="xcard"><div class="h">P/L (${J.range === "all" ? "all saved" : "last " + J.range + " days"}, after fees)</div><div class="v ${cls(a?.pl)}">${usd(a?.pl)}</div>
        <div class="s">${a ? `${a.n} trades · win rate ${pct(a.winRate)} · ${usd(a.expectancy)} per trade` : "No closed trades yet."}</div></div>
      <div class="xcard"><div class="h">When you followed your rules</div><div class="v ${cls(rf?.expectancy)}">${rf ? usd(rf.expectancy) + " / trade" : "–"}</div>
        <div class="s">${rf ? `${rf.n} trades with no rule flags · ${usd(rf.pl)} total` : "–"}</div></div>
      <div class="xcard"><div class="h">When you broke one</div><div class="v ${cls(fsum)}">${flagged.length ? usd(fsum / flagged.length) + " / trade" : "–"}</div>
        <div class="s">${flagged.length ? `${flagged.length} flagged trades · ${usd(fsum)} total` : "No flagged trades."}</div></div>
    </div>`;
    const groups = [["byRegime", "Gamma regime at entry"], ["byFlip", "Price vs the flip"], ["bySetup", "Dashboard setup"], ["byTime", "Time of day"],
      ["byVol", "IV at entry"], ["byDirection", "Position type"], ["byUnderlying", "Underlying"]];
    const gtables = groups.filter(([k]) => (s[k] || []).length).map(([k, title]) =>
      `<div><div class="xsec">${title}</div><table class="ttbl xtbl">${statHead}<tbody>${s[k].map((r) => statRow(r)).join("")}</tbody></table></div>`).join("");
    const ftable = (s.flags || []).length ? `<div class="xsec">Rule checks (a trade can have several)</div><table class="ttbl xtbl">${statHead}<tbody>${s.flags.map((r) => statRow(r)).join("")}</tbody></table>` : "";
    const trow = (t, open) => {
      const c = t.ctx || {};
      const reg = c.regime ? `<span class="${c.regime === "positive" ? "" : "xneg"}">${c.regime === "positive" ? "+γ" : "−γ"}</span>${c.flipDistPct != null ? ` <span class="xdim">${c.flipDistPct > 0 ? "+" : ""}${c.flipDistPct}% vs flip</span>` : ""}` : '<span class="xdim">–</span>';
      const setup = c.setup ? `<span class="xchip ok">${esc(c.setup.kind)}${c.setup.stars ? " " + "★".repeat(c.setup.stars) : ""}</span>` : "";
      const flags = (t.flags || []).filter((f) => f !== "No dashboard setup").map((f) => `<span class="xchip">${esc(f)}</span>`).join("");
      const ns = !c.setup ? '<span class="xchip info">No setup</span>' : "";
      const pl = open ? (t.openPL != null ? `<span class="${cls(t.openPL)}">${usd(t.openPL)}</span> <span class="xdim">open</span>` : '<span class="xdim">open</span>') : `<b class="${cls(t.pl)}">${usd(t.pl)}</b>`;
      return `<tr><td class="l">${dte(t.entryTime)} ${tme(t.entryTime)}</td><td class="l">${esc(contractName(t))}</td><td class="l">${t.side}</td>
        <td>${open ? (t.openQty ?? t.qty) : t.qty}</td><td>${p2(t.entry)}</td><td>${open ? "–" : p2(t.exit)}</td><td>${pl}</td>
        <td>${t.minutes != null ? (t.minutes >= 60 ? (t.minutes / 60).toFixed(1) + "h" : Math.round(t.minutes) + "m") : "–"}</td>
        <td class="l">${reg}</td><td class="l">${setup}${ns}${flags}</td>
        <td class="l"><input class="xnoteIn" data-note="${esc(t.id)}" value="${esc(t.note || "")}" placeholder="note…"></td></tr>`;
    };
    const head = `<thead><tr><th class="l">Opened</th><th class="l">Contract</th><th class="l">Side</th><th>Qty</th><th>Entry</th><th>Exit</th><th>P/L</th><th>Held</th>
      <th class="l">At entry</th><th class="l">Setup / rule checks</th><th class="l">Note</th></tr></thead>`;
    const openT = (d.open || []).length ? `<div class="xsec">Open now</div><table class="ttbl xtbl">${head}<tbody>${d.open.map((t) => trow(t, true)).join("")}</tbody></table>` : "";
    b.innerHTML = `<div class="xrow"><b>Trade journal</b>
        <select id="jRange">${["7", "30", "90", "all"].map((x) => `<option value="${x}" ${J.range === x ? "selected" : ""}>${x === "all" ? "All saved" : "Last " + x + " days"}</option>`).join("")}</select>
        <button id="jRefresh">↻ Check ${BRK} now</button><span class="xdim">updated ${esc(d.updated)}${d.demo ? " · sample trades" : ""}</span></div>
      ${d.error ? `<div class="xneg" style="margin-bottom:8px">${BRK}: ${esc(d.error)} (showing saved trades)</div>` : ""}
      ${cards}${openT}
      <div class="xsec">Closed trades</div>
      ${(d.trades || []).length ? `<div style="overflow-x:auto"><table class="ttbl xtbl">${head}<tbody>${d.trades.map((t) => trow(t, false)).join("")}</tbody></table></div>` : '<div class="xdim">No closed trades in this range.</div>'}
      ${ftable}
      <div class="xgrid2">${gtables}</div>
      <div class="xnote">Read-only: fills come from ${BRK}'s transaction history (checked at most once a minute) and are paired first-in-first-out per contract; P/L includes commissions and fees.
      "At entry" is what the dashboard had saved at that minute (gamma regime, distance to the flip) and only exists for times the dashboard was running.
      A setup counts when a dashboard setup in the same direction fired on that symbol within the 20 minutes before the fill.
      Rule checks: bought options while IV was rich, sold while cheap, breakout trades in positive gamma, fades in negative gamma, opened after the daily loss limit or over the trade limit, 0DTE opened in the last 30 minutes.</div>`;
    $("jRange").onchange = async (e) => { J.range = e.target.value; await jLoad(); jPaint(); };
    $("jRefresh").onclick = async () => { $("jRefresh").disabled = true; await jLoad(true); jPaint(); };
  }
  $("tBody") && $("tBody").addEventListener("change", async (ev) => {
    const el = ev.target.closest("[data-note]"); if (!el) return;
    try {
      await getJSON("/api/journal/note", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: el.dataset.note, text: el.value }) });
      el.style.borderColor = "#16a34a"; setTimeout(() => (el.style.borderColor = ""), 1200);
    } catch (e) { el.style.borderColor = "#ef4444"; el.title = "Not saved: " + e.message; }
  });
  TAB_EXT.journal = { load: () => jLoad(false), render: jPaint, reset: () => { J.data = null; }, every: 60 };

  // ------------------------------------------------------------ ⑨ Dealer greeks
  function flowWord(v) {
    if (v == null) return "–";
    if (Math.abs(v) < 0.05) return "about $0";
    return v > 0 ? `dealers buy ~$${Math.abs(v).toFixed(1)}M` : `dealers sell ~$${Math.abs(v).toFixed(1)}M`;
  }
  function gPaint() {
    const b = $("tBody");
    const d = window.TRADE_DATA && window.TRADE_DATA.gex;
    if (!d || d.vannaFlow === undefined) { b.innerHTML = '<div class="xdim">Loading…</div>'; return; }
    const ro = d.rolloff || {}, nr = ro.nearest || {}, af = ro.after || {};
    const exps = ro.byExp || [];
    const maxS = Math.max(0.0001, ...exps.map((x) => x.share));
    const kindTag = (x, i) => [i === 0 ? '<span class="xchip info">nearest</span>' : "", x.kind ? `<span class="xchip">${x.kind} OPEX</span>` : ""].join("");
    const ch = d.charmHours;
    const chText = ch == null ? "" : ch >= 24 ? `over the next ${(ch / 24).toFixed(1)} days` : `over the next ${ch >= 1 ? ch.toFixed(1) + " hours" : Math.round(ch * 60) + " minutes"} (to the close)`;
    const cmp = (now, after) => now == null && after == null ? "–" : `${after != null ? (+after).toFixed(after % 1 ? 2 : 0) : "none"} <span class="xdim">(now ${now != null ? (+now).toFixed(now % 1 ? 2 : 0) : "none"})</span>`;
    const cards = `<div class="xcards">
      <div class="xcard"><div class="h">Charm: time passing alone</div><div class="v ${cls(d.charmFlow)}">${flowWord(d.charmFlow)}</div>
        <div class="s">${esc(chText)}, if price and IV don't change. ${d.charmFlow > 0 ? "Steady buying supports price into the close." : d.charmFlow < 0 ? "Steady selling weighs on price into the close." : ""}</div></div>
      <div class="xcard"><div class="h">Vanna: if IV falls 1 point</div><div class="v ${cls(d.vannaFlow)}">${flowWord(d.vannaFlow)}</div>
        <div class="s">If IV rises 1 point, the opposite. ${d.vannaFlow > 0 ? "An IV crush (after an event, or a calm grind) pushes dealers to buy: the classic \"vanna rally\"." : d.vannaFlow < 0 ? "An IV crush makes dealers sell." : ""}</div></div>
      <div class="xcard"><div class="h">Gamma expiring ${nr.exp ? "on " + esc(nr.exp.slice(5).replace("-", "/")) : ""}</div><div class="v">${pct(nr.share)}</div>
        <div class="s">of the gamma in this window expires with the nearest expiration${ro.byFriday ? `; ${pct(ro.byFriday.share)} by Friday ${esc(ro.byFriday.date.slice(5).replace("-", "/"))}` : ""}${ro.nextOpex ? `; ${pct(ro.nextOpex.byThen)} by ${ro.nextOpex.kind} OPEX ${esc(ro.nextOpex.exp.slice(5).replace("-", "/"))}` : ""}.
        ${nr.share >= 0.4 ? "A big share: walls are likely to weaken once it expires." : ""}</div></div>
      <div class="xcard"><div class="h">After ${nr.exp ? esc(nr.exp.slice(5).replace("-", "/")) : "the nearest"} expires</div>
        <div class="s" style="font-size:13px;color:var(--text)">Call wall ${cmp(d.callWall?.strike, af.callWall)}<br>Put wall ${cmp(d.putWall?.strike, af.putWall)}<br>Flip ${cmp(d.flip, af.flip)}<br>Net GEX ${fmtM(af.netGEX)} <span class="xdim">(now ${fmtM(d.netGEX)})</span></div></div>
    </div>`;
    const erows = exps.map((x, i) => `<tr><td class="l">${esc(x.exp)} ${kindTag(x, i)}</td>
      <td class="l"><span class="xbar" style="width:${Math.round(140 * x.share / maxS)}px;background:#22d3ee"></span> ${pct(x.share, 1)}</td>
      <td class="${cls(x.net)}">${fmtM(x.net)}</td><td class="${cls(x.vanna)}">${fmtM(x.vanna)}</td><td class="${cls(x.charm)}">${fmtM(x.charm)}</td></tr>`).join("");
    const spot = d.spot;
    const near = (d.greekStrikes || []).filter((r) => Math.abs(r.strike - spot) / spot <= 0.025);
    const mx = Math.max(0.01, ...near.map((r) => Math.max(Math.abs(r.vanna), Math.abs(r.charm))));
    const bar = (v) => `<span class="xbar" style="width:${Math.round(70 * Math.abs(v) / mx)}px;background:${v >= 0 ? "#22c55e" : "#ef4444"}"></span>`;
    const srows = near.slice().reverse().map((r) => `<tr${Math.abs(r.strike - spot) < 0.5 ? ' style="background:#1a2233"' : ""}><td class="l">${r.strike}</td>
      <td class="${cls(r.gex)}">${fmtM(r.gex)}</td><td class="l">${bar(r.vanna)} <span class="${cls(r.vanna)}">${fmtM(r.vanna)}</span></td>
      <td class="l">${bar(r.charm)} <span class="${cls(r.charm)}">${fmtM(r.charm)}</span></td></tr>`).join("");
    b.innerHTML = `${cards}
      <div class="xgrid2"><div><div class="xsec">By expiration</div><table class="ttbl xtbl"><thead><tr><th class="l">Expiration</th><th class="l">Share of gamma</th><th>Net GEX</th><th>Vanna (IV −1)</th><th>Charm</th></tr></thead><tbody>${erows}</tbody></table></div>
      <div><div class="xsec">By strike, near ${p2(spot)}</div><table class="ttbl xtbl"><thead><tr><th class="l">Strike</th><th>GEX</th><th class="l">Vanna (IV −1)</th><th class="l">Charm</th></tr></thead><tbody>${srows}</tbody></table></div></div>
      <div class="xnote">Flows are the dealers' hedge trades in the underlying, in $ millions (+ = dealers buy). Same dealer assumption as the GEX (${esc(d.dealerModel || "standard")}) and the same expirations window.
      Charm: delta changes as time passes, so dealers re-hedge even if price doesn't move; it is strongest in the last hours before expiration (0DTE charm is measured to 30 minutes before the close).
      Vanna: delta changes when IV changes. Gamma roll-off: when an expiration holds a big share of the gamma, the levels it creates disappear with it, and price often moves more freely afterwards (especially after monthly OPEX).
      Estimates from Black-Scholes with each contract's IV.</div>`;
  }
  TAB_EXT.greeks = { load: async () => {}, render: gPaint, reset: () => {} };

  // ------------------------------------------------------------ ⑩ IV skew
  const V = { data: null, err: null, sym: null };
  async function vLoad() {
    try { V.data = await getJSON(`/api/iv?symbol=${encodeURIComponent(sym())}`); V.err = null; V.sym = sym(); }
    catch (e) { V.err = e.message; }
  }
  function svgChart(series, opts) {
    // series: [{pts:[[x,y]], color, dash, label}]; opts: {xlab, ylab, vline, xfmt}
    const W = opts.W || 560, H = opts.H || 240, L = 44, R = 12, T = 14, B = 30;
    const all = series.flatMap((s) => s.pts).filter((p) => p[1] != null && isFinite(p[1]));
    if (!all.length) return '<div class="xdim">No data.</div>';
    let x0 = Math.min(...all.map((p) => p[0])), x1 = Math.max(...all.map((p) => p[0]));
    let y0 = Math.min(...all.map((p) => p[1])), y1 = Math.max(...all.map((p) => p[1]));
    if (x1 === x0) { x0 -= 1; x1 += 1; }
    const pad = Math.max(0.5, (y1 - y0) * 0.12); y0 -= pad; y1 += pad;
    const X = (x) => L + (x - x0) / (x1 - x0) * (W - L - R), Y = (y) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
    let g = "";
    for (let i = 0; i <= 4; i++) {
      const y = y0 + (y1 - y0) * i / 4;
      g += `<line x1="${L}" x2="${W - R}" y1="${Y(y)}" y2="${Y(y)}" stroke="#1e2430"/><text x="${L - 6}" y="${Y(y) + 4}" fill="#7d8594" font-size="10" text-anchor="end">${y.toFixed(1)}</text>`;
    }
    let prevLab = null;
    for (let i = 0; i <= 4; i++) {
      const x = x0 + (x1 - x0) * i / 4;
      const lab = opts.xfmt ? opts.xfmt(x) : (x1 - x0 < 8 ? x.toFixed(1) : x.toFixed(0));
      if (lab === prevLab) continue;       // no repeated tick labels on short axes
      prevLab = lab;
      g += `<text x="${X(x)}" y="${H - 10}" fill="#7d8594" font-size="10" text-anchor="middle">${lab}</text>`;
    }
    if (opts.vline != null && opts.vline >= x0 && opts.vline <= x1) g += `<line x1="${X(opts.vline)}" x2="${X(opts.vline)}" y1="${T}" y2="${H - B}" stroke="#facc15" stroke-dasharray="4 3"/>`;
    let leg = "", lx = L + 6;
    for (const s of series) {
      const pts = s.pts.filter((p) => p[1] != null && isFinite(p[1]));
      if (!pts.length) continue;
      g += `<polyline fill="none" stroke="${s.color}" stroke-width="2" ${s.dash ? 'stroke-dasharray="5 4"' : ""} points="${pts.map((p) => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(" ")}"/>`;
      if (pts.length < 25) g += pts.map((p) => `<circle cx="${X(p[0]).toFixed(1)}" cy="${Y(p[1]).toFixed(1)}" r="2.5" fill="${s.color}"/>`).join("");
      leg += `<rect x="${lx}" y="${T}" width="10" height="3" fill="${s.color}"/><text x="${lx + 14}" y="${T + 5}" fill="#aab3c2" font-size="10">${esc(s.label)}</text>`;
      lx += 22 + s.label.length * 5.6;
    }
    return `<svg class="xsvg" viewBox="0 0 ${W} ${H}">${g}${leg}<text x="${W - R}" y="${H - 1}" fill="#7d8594" font-size="9.5" text-anchor="end">${esc(opts.xlab || "")}</text></svg>`;
  }
  function vPaint() {
    const b = $("tBody");
    if (V.err) { b.innerHTML = `<div class="xneg">Could not load IV data: ${esc(V.err)}</div>`; return; }
    const d = V.data;
    if (!d || V.sym !== sym()) { b.innerHTML = '<div class="xdim">Loading…</div>'; return; }
    const t30 = d.term.find((x) => x.exp === d.month) || d.term[0];
    const rr = d.rr25;
    const rrText = rr == null ? "Not enough strikes to measure." :
      rr > 0.5 ? `Downside puts cost ${rr.toFixed(1)} vol points more than upside calls: normal fear premium${rr > 6 ? ", and a lot of it" : ""}.` :
      rr < -0.5 ? `Upside calls cost ${(-rr).toFixed(1)} vol points more than puts: traders are chasing upside (unusual for an index).` : "Puts and calls are priced about the same.";
    const pctTxt = (p, what) => p == null ? `Needs 5+ saved days to compare (one reading is saved each trading day after 10:00 ET).` :
      `Higher than ${Math.round(p * 100)}% of the last ${d.history.length} saved days${p >= 0.8 ? ` (${what} is high)` : p <= 0.2 ? ` (${what} is low)` : ""}.`;
    const shapeTxt = { inverted: "Inverted: near-term options cost more than later ones. Traders expect a big move soon (event, selloff). Moves tend to be larger and IV can fall fast afterwards.",
      flat: "Flat: near and later expirations are priced about the same.", normal: "Normal (upward sloping): calm market, later expirations cost more per day of risk." }[d.shape] || "";
    const front = d.term[0];
    const cards = `<div class="xcards">
      <div class="xcard"><div class="h">Skew: 25-delta put minus call IV (${esc(t30.exp.slice(5).replace("-", "/"))}, ${t30.dte}d)</div><div class="v">${rr == null ? "–" : (rr > 0 ? "+" : "") + rr.toFixed(1) + " pts"}</div>
        <div class="s">${esc(rrText)} ${esc(pctTxt(d.pct?.rr25, "fear"))}</div></div>
      <div class="xcard"><div class="h">At-the-money IV (${t30.dte}d)</div><div class="v">${t30.atm.toFixed(1)}%</div>
        <div class="s">Expected move to ${esc(t30.exp.slice(5).replace("-", "/"))}: ±${p2(t30.move)}. ${esc(pctTxt(d.pct?.atm30, "IV"))}</div></div>
      <div class="xcard"><div class="h">Term structure</div><div class="v">${d.shape ? d.shape[0].toUpperCase() + d.shape.slice(1) : "–"}</div>
        <div class="s">Front ${front.atm.toFixed(1)}% (${front.dte}d) vs ${t30.atm.toFixed(1)}% (${t30.dte}d). ${esc(shapeTxt)}</div></div>
    </div>`;
    const sm = (arr) => arr.map((p) => [p.strike, p.iv]);
    const smile = svgChart([
      { pts: sm(d.smile.front), color: "#22d3ee", label: `${d.front.slice(5).replace("-", "/")} (nearest)` },
      ...(d.month !== d.front ? [{ pts: sm(d.smile.month), color: "#f59e0b", label: `${d.month.slice(5).replace("-", "/")} (~30d)` }] : []),
    ], { xlab: `strike (yellow = price ${p2(d.spot)}) · out-of-the-money IV %`, vline: d.spot });
    const term = svgChart([
      { pts: d.term.map((x) => [x.dte, x.atm]), color: "#e2e8f0", label: "ATM" },
      { pts: d.term.map((x) => [x.dte, x.put25]), color: "#ef4444", label: "25Δ put", dash: true },
      { pts: d.term.map((x) => [x.dte, x.call25]), color: "#22c55e", label: "25Δ call", dash: true },
    ], { xlab: "days to expiration · IV %" });
    const trows = d.term.map((x) => `<tr><td class="l">${esc(x.exp)} ${x.kind ? `<span class="xchip">${x.kind} OPEX</span>` : ""}</td><td>${x.dte}</td><td>${x.atm.toFixed(1)}%</td>
      <td>${x.put25 != null ? x.put25.toFixed(1) + "%" : "–"}</td><td>${x.call25 != null ? x.call25.toFixed(1) + "%" : "–"}</td>
      <td>${x.rr25 != null ? (x.rr25 > 0 ? "+" : "") + x.rr25.toFixed(1) : "–"}</td><td>±${p2(x.move)}</td></tr>`).join("");
    const hist = d.history.length >= 2 ? svgChart([
      { pts: d.history.map((h, i) => [i, h.rr25]), color: "#ef4444", label: "skew (25Δ put − call)" },
      { pts: d.history.map((h, i) => [i, h.atm30]), color: "#e2e8f0", label: "ATM IV ~30d" },
    ], { W: 1100, H: 220, xlab: `saved days (${d.history[0].day} → ${d.history[d.history.length - 1].day})`, xfmt: (i) => (d.history[Math.round(i)] || {}).day?.slice(5) || "" }) : "";
    b.innerHTML = `${cards}<div class="xgrid2"><div><div class="xsec">Smile</div>${smile}</div><div><div class="xsec">Term structure</div>${term}</div></div>
      ${hist ? `<div class="xsec">History</div>${hist}` : ""}
      <div class="xsec">By expiration</div><table class="ttbl xtbl"><thead><tr><th class="l">Expiration</th><th>Days</th><th>ATM IV</th><th>25Δ put IV</th><th>25Δ call IV</th><th>Skew</th><th>Expected move</th></tr></thead><tbody>${trows}</tbody></table>
      <div class="xnote">${d.demo ? "Sample data (the demo chain has a typical smile added). " : ""}Uses each option's IV from ${BRK}; junk prints far from the at-the-money IV are ignored.
      Skew is the 25-delta put IV minus the 25-delta call IV of the expiration nearest 30 days. Rich skew: put spreads and put selling pay more, downside protection is expensive.
      Updated ${esc(d.updated)}.</div>`;
  }
  TAB_EXT.iv = { load: vLoad, render: vPaint, reset: () => { V.data = null; }, every: 60 };
})();
