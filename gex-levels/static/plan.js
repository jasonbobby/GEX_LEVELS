// Game plan panel, Simple / Pro mode, help guide.
"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const st = { plan: null, err: null, busy: false };
  const p2 = (x) => (x == null ? "–" : Number(x).toFixed(2));
  const stars = (n) => `<span class="stars" title="${n} of 5: level strength (GEX size, other levels at the same price, and how this kind of level has held in your level log)">${"★".repeat(n)}<span class="off">${"★".repeat(5 - n)}</span></span>`;
  const store = window.store || { get: (k, d) => { try { const v = localStorage.getItem("gex." + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set: (k, v) => { try { localStorage.setItem("gex." + k, JSON.stringify(v)); } catch (e) {} } };
  const G = () => ({ data: typeof data !== "undefined" ? data : null, symbol: typeof symbol !== "undefined" ? symbol : "QQQ", tf: typeof tf !== "undefined" ? tf : "5m" });
  const symOf = (s) => (s || "").split(" ")[0].replace(/^\$/, "");
  const planFor = (d) => (st.plan && d && symOf(st.plan.symbol) === symOf(d.symbol) ? st.plan : null);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  // ---------------------------------------------------------------- styles
  const css = `
  .modeSw { display: inline-flex; border: 1px solid var(--line); border-radius: 7px; overflow: hidden; margin: 0 4px 0 2px; }
  .modeSw button { border: 0; border-radius: 0; padding: 4px 11px; background: transparent; color: var(--muted); }
  .modeSw button.on { background: #0e3a4a; color: #e0f2fe; }
  #helpBtn { width: 30px; padding: 3px 0; font-weight: 700; }
  #planBtn.on { border-color: #38bdf8; color: #38bdf8; }
  #planPanel { display: none; width: 410px; border-left: 1px solid var(--line); overflow-y: auto; padding: 12px 14px 30px; background: #0f1115; }
  body.simple #planPanel, body.planopen #planPanel { display: block; }
  body.simple #side, body.planopen #side { display: none !important; }
  body.trademode #planPanel, body.heatmode #planPanel, body.scanmode #planPanel { display: none !important; }
  body.simple #gsrc, body.simple #dmodel, body.simple #every, body.simple #viewBtn, body.simple #scanBtn, body.simple #expBtn, body.simple #planBtn,
  body.simple .toolbar label.tg, body.simple .toolbar .sep, body.simple #indBtn,
  body.simple button.tf[data-tf="30m"], body.simple button.tf[data-tf="4h"], body.simple button.tf[data-tf="W"], body.simple button.tf[data-tf="M"] { display: none !important; }
  body.simple #indPanes, body.simple #histWrap { display: none !important; }
  .pp-phase { display: flex; align-items: center; gap: 8px; color: var(--muted); font-size: 12px; margin-bottom: 8px; }
  .pp-phase .pill { background: #1e293b; color: #cbd5e1; border-radius: 999px; padding: 2px 9px; font-weight: 600; }
  .pp-head { font-size: 15.5px; line-height: 1.45; font-weight: 600; color: #f1f5f9; margin: 2px 0 10px; }
  .pp-tags { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 10px; }
  .pp-tag { border: 1px solid var(--line); border-radius: 6px; padding: 3px 9px; font-weight: 600; font-size: 12.5px; }
  .pp-tag.bull { color: #4ade80; border-color: #14532d; } .pp-tag.bear { color: #f87171; border-color: #7f1d1d; } .pp-tag.neu { color: #cbd5e1; }
  .pp-tag.pos { color: #22d3ee; border-color: #0e7490; } .pp-tag.neg { color: #c084fc; border-color: #6b21a8; }
  .pp-h { font-size: 11.5px; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); margin: 16px 0 7px; font-weight: 600; display: flex; align-items: center; gap: 6px; }
  .pp-h .q { cursor: help; border: 1px solid var(--line); border-radius: 50%; width: 15px; height: 15px; display: inline-flex; align-items: center; justify-content: center; font-size: 10px; }
  .pp-why { margin: 0; padding-left: 16px; color: #cbd5e1; font-size: 12.5px; line-height: 1.5; }
  .lad { border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
  .lad .row { display: grid; grid-template-columns: 66px 62px 1fr auto; gap: 8px; align-items: center; padding: 6px 10px; border-top: 1px solid #1b2029; font-size: 12.5px; }
  .lad .row:first-child { border-top: 0; }
  .lad .row.res .px { color: #f87171; } .lad .row.sup .px { color: #4ade80; }
  .lad .row .lbl { color: #cbd5e1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .lad .row .d { color: var(--muted); font-size: 11.5px; }
  .lad .now { background: #172033; font-weight: 700; color: #f8fafc; }
  .stars { color: #fbbf24; letter-spacing: -1px; font-size: 12px; } .stars .off { color: #334155; }
  .card { border: 1px solid var(--line); border-radius: 8px; padding: 9px 11px; margin-bottom: 8px; background: #111520; }
  .card .t { font-weight: 700; display: flex; align-items: center; gap: 7px; }
  .card .t .side { font-size: 11px; padding: 1px 7px; border-radius: 4px; }
  .side.long { background: #14532d; color: #bbf7d0; } .side.short { background: #7f1d1d; color: #fecaca; } .side.range, .side.wait { background: #1e293b; color: #cbd5e1; }
  .card .x { color: #cbd5e1; font-size: 12.5px; line-height: 1.45; margin: 4px 0; }
  .card .nums { display: flex; gap: 12px; flex-wrap: wrap; font-size: 12px; color: var(--muted); margin-top: 4px; }
  .card .nums b { color: #e5e7eb; font-weight: 600; }
  .card .act { margin-top: 7px; display: flex; gap: 8px; align-items: center; }
  .card .act button { padding: 3px 10px; font-size: 12px; }
  .card.done { opacity: .55; }
  .st-active { color: #fbbf24; } .st-target { color: #4ade80; } .st-stopped { color: #f87171; } .st-expired { color: var(--muted); }
  .pp-idea { color: #cbd5e1; font-size: 12.5px; line-height: 1.5; margin: 0 0 6px; padding-left: 10px; border-left: 2px solid #334155; }
  .edgeb { margin-top: 6px; font-size: 12px; padding: 4px 8px; border-radius: 6px; cursor: pointer; line-height: 1.4; }
  .eb-proven { background: #0f2e1d; color: #86efac; border: 1px solid #14532d; } .eb-losing { background: #2a0f12; color: #fca5a5; border: 1px solid #7f1d1d; }
  .eb-negative { background: #2a2110; color: #fcd34d; border: 1px solid #5b4511; } .eb-positive { background: #12261b; color: #a7f3d0; border: 1px solid #1f4d33; }
  .eb-data { background: #151b26; color: #94a3b8; border: 1px solid #263041; }
  .pp-tag.vrich { color: #fbbf24; border-color: #78350f; } .pp-tag.vcheap { color: #4ade80; border-color: #14532d; } .pp-tag.vfair { color: #cbd5e1; }
  .pp-struct { font-size: 12px; color: #93c5fd; margin-top: 4px; }
  .pp-foot { color: var(--muted); font-size: 11.5px; margin-top: 16px; line-height: 1.5; }
  .emb { height: 6px; background: #1e293b; border-radius: 3px; overflow: hidden; margin-top: 4px; }
  .emb i { display: block; height: 100%; background: linear-gradient(90deg, #22c55e, #fbbf24 70%, #ef4444); }
  @media (max-width: 1250px) { #planPanel { width: 330px; } }
  #helpPanel { position: fixed; top: 0; right: 0; bottom: 0; width: 520px; max-width: 95vw; background: #0f141c; border-left: 1px solid var(--line);
    z-index: 60; overflow-y: auto; padding: 18px 22px 40px; display: none; box-shadow: -10px 0 40px rgba(0,0,0,.5); }
  #helpPanel.open { display: block; }
  #helpPanel h2 { margin: 0 0 4px; font-size: 18px; } #helpPanel h3 { margin: 18px 0 6px; font-size: 14px; color: #e2e8f0; }
  #helpPanel p, #helpPanel li { color: #cbd5e1; font-size: 13px; line-height: 1.55; } #helpPanel ul { padding-left: 18px; margin: 4px 0; }
  #helpPanel dt { font-weight: 700; color: #f1f5f9; margin-top: 9px; font-size: 13px; } #helpPanel dd { margin: 2px 0 0; color: #cbd5e1; font-size: 13px; line-height: 1.5; }
  #helpPanel .x { position: absolute; top: 12px; right: 14px; }
  #welcome { position: fixed; inset: 0; background: rgba(0,0,0,.6); z-index: 70; display: none; align-items: center; justify-content: center; }
  #welcome.open { display: flex; }
  #welcome .box { width: 560px; max-width: 94vw; background: #111827; border: 1px solid var(--line); border-radius: 12px; padding: 22px 24px; }
  #welcome h2 { margin: 0 0 8px; } #welcome p, #welcome li { color: #cbd5e1; line-height: 1.55; font-size: 13.5px; }
  #welcome .btns { display: flex; gap: 10px; margin-top: 16px; } #welcome .btns button { padding: 7px 14px; }
  #welcome .primary, .primary { background: #0e7490; border-color: #0e7490; color: #fff; }
  `;
  const style = document.createElement("style"); style.textContent = css; document.head.appendChild(style);

  // ---------------------------------------------------------------- header controls + containers
  const brand = document.querySelector("header .brand");
  const sw = document.createElement("div"); sw.className = "modeSw";
  sw.innerHTML = `<button id="mSimple" title="Clean view: key levels, today's plan and live setups">Simple</button><button id="mPro" title="Every tool and setting">Pro</button>`;
  brand.after(sw);
  const helpBtn = document.createElement("button"); helpBtn.id = "helpBtn"; helpBtn.textContent = "?"; helpBtn.title = "How to use this dashboard";
  const planBtn = document.createElement("button"); planBtn.id = "planBtn"; planBtn.textContent = "📋 Plan"; planBtn.title = "Show today's game plan instead of the GEX panel";
  const spacer = document.querySelector("header .spacer");
  spacer.before(planBtn); spacer.before(helpBtn);
  const pp = document.createElement("div"); pp.id = "planPanel"; document.querySelector("main").appendChild(pp);
  const hp = document.createElement("div"); hp.id = "helpPanel"; document.body.appendChild(hp);
  const wl = document.createElement("div"); wl.id = "welcome"; document.body.appendChild(wl);

  function isSimple() { return document.body.classList.contains("simple"); }
  function setUi(mode) {
    document.body.classList.toggle("simple", mode === "simple");
    $("mSimple").classList.toggle("on", mode === "simple"); $("mPro").classList.toggle("on", mode !== "simple");
    store.set("uiMode", mode);
    if (mode === "simple") refresh();
    if (mode === "simple" && window.setMode && !document.body.classList.contains("trademode")) window.setMode("chart");
    if (mode === "simple" && !["1m", "5m", "15m", "1h", "D"].includes(G().tf)) document.querySelector('button.tf[data-tf="5m"]')?.click();
    redraw();
  }
  function redraw() {
    if (G().data) { drawLevels(); renderStats(); }
    if (window.drawBars) requestAnimationFrame(window.drawBars);
    render();
  }
  $("mSimple").onclick = () => setUi("simple");
  $("mPro").onclick = () => setUi("pro");
  planBtn.onclick = () => { const on = !document.body.classList.contains("planopen"); document.body.classList.toggle("planopen", on); planBtn.classList.toggle("on", on); store.set("planOpen", on); render(); if (on) refresh(); };
  helpBtn.onclick = (e) => { e.stopPropagation(); hp.classList.toggle("open"); };
  document.addEventListener("click", (e) => { if (hp.classList.contains("open") && !hp.contains(e.target) && e.target !== helpBtn) hp.classList.remove("open"); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { hp.classList.remove("open"); wl.classList.remove("open"); } });

  // ---------------------------------------------------------------- data
  async function refresh() {
    if (st.busy || !(isSimple() || document.body.classList.contains("planopen"))) return;   // only when the plan is on screen
    st.busy = true;
    try {
      const q = new URLSearchParams({ symbol: G().symbol, days: $("days").value, dealer: $("dmodel") ? $("dmodel").value : "standard" });
      const r = await fetch(`/api/plan?${q}`); const d = await r.json();
      if (!r.ok || d.error) throw new Error(d.error || r.statusText);
      st.plan = d; st.err = null;
    } catch (e) { st.err = e.message; }
    st.busy = false;
    window.PLAN = st.plan;
    if (isSimple() && G().data) { drawLevels(); renderStats(); }
    render();
  }
  window.planRefresh = refresh;

  // simple-mode chart lines: scored zones only
  window.planDrawLevels = function (line, L) {
    const p = isSimple() ? planFor(G().data) : null;
    if (!p) return false;
    const zs = p.zones.filter((z) => z.stars >= 2).sort((a, b) => b.stars - a.stars).slice(0, 8);
    zs.forEach((z) => {
      const flip = z.kinds.includes("flip") && z.kinds.length === 1;
      const col = flip ? "#facc15" : z.role === "resistance" ? "#f87171" : z.role === "support" ? "#4ade80" : "#e5e7eb";
      line(z.price, col, z.stars >= 4 ? 3 : z.stars >= 3 ? 2 : 1, flip ? L.Dashed : L.Solid, `${"★".repeat(z.stars)} ${z.label.split(" · ")[0]}`);
    });
    return true;
  };

  // simple-mode chips
  window.simpleStats = function (d) {
    const p = planFor(d), chips = [];
    chips.push(`<div class="chip"><span class="k">${esc(d.symbol)}</span><b id="spotChip">${d.spot.toFixed(2)}</b></div>`);
    if (p) {
      const bc = p.bias.label === "Bullish" ? "bull" : p.bias.label === "Bearish" ? "bear" : "neu";
      chips.push(`<div class="chip pp-tag ${p.regime.positive ? "pos" : "neg"}" title="${esc(p.regime.text)}">${p.regime.name}</div>`);
      chips.push(`<div class="chip pp-tag ${bc}" title="${esc(p.bias.reasons.join(" · "))}">${p.bias.label}</div>`);
      chips.push(`<div class="chip"><span class="k">Day</span>${p.dayType}</div>`);
      const up = p.above.find((z) => z.stars >= 2 && z.price > d.spot) || p.above[0], dn = p.below.find((z) => z.stars >= 2 && z.price < d.spot) || p.below[0];
      if (up) chips.push(`<div class="chip" title="${esc(up.label)}"><span class="k">▲ Next</span>${p2(up.price)} ${stars(up.stars)}</div>`);
      if (dn) chips.push(`<div class="chip" title="${esc(dn.label)}"><span class="k">▼ Next</span>${p2(dn.price)} ${stars(dn.stars)}</div>`);
      if (p.vol && p.vol.state) chips.push(`<div class="chip pp-tag v${p.vol.state}" title="${esc(p.vol.text)}">${p.vol.label}</div>`);
      if (p.emUsed != null) chips.push(`<div class="chip" title="How much of today's expected move price has already covered"><span class="k">Expected move used</span>${Math.round(p.emUsed * 100)}%</div>`);
    } else chips.push(`<div class="chip"><span class="k">Plan</span>${st.err ? `<span title="${esc(st.err)}" style="color:#fbbf24">unavailable, retrying</span>` : "loading…"}</div>`);
    return chips.join("");
  };

  // ---------------------------------------------------------------- panel
  function planBtnHtml(p, label) {
    if (!p || p.entry == null || p.target == null || p.stop == null || !p.dir) return "";
    const enc = encodeURIComponent(JSON.stringify({ dir: p.dir, entry: p.entry, target: p.target, stop: p.stop }));
    return `<button class="primary" data-plan="${enc}" title="Open the Trade planner with this entry, target and stop to compare contracts">${label || "Plan this"}</button>`;
  }
  const STRUCT = { long: "a single option", debit: "a debit spread", credit: "a credit spread" };
  const Rf = (v) => (v == null ? "–" : `${v > 0 ? "+" : ""}${v.toFixed(2)}R`);
  function edgeHtml(e, vol) {
    let out = "";
    if (e) {
      const where = [e.scope && e.scope !== "demo" ? e.scope : "", e.where && e.where !== "all regimes" ? e.where : ""].filter(Boolean).join(", ");
      const sc = where ? ` (${esc(where)})` : "";
      const win = e.win != null ? `, ${Math.round(e.win * 100)}% winners` : "";
      const txt = e.v === "proven" ? `✅ Proven edge: ${Rf(e.exp)} per trade${win}, ${e.n} signals${sc}`
        : e.v === "losing" ? `⛔ This setup has lost money: ${Rf(e.exp)} per trade over ${e.n} signals${sc}. Skip it.`
        : e.v === "negative" ? `⚠ Negative so far: ${Rf(e.exp)} per trade over ${e.n} signals${sc}`
        : e.v === "positive" ? `Positive so far: ${Rf(e.exp)} per trade over ${e.n} signals${sc}, not proven yet`
        : `Track record: ${e.n} of 20 signals needed before a verdict`;
      out += `<div class="edgeb eb-${e.v}" data-go="edge" title="Open the Edge tab">${txt}${e.fading ? " · fading lately" : ""}</div>`;
    }
    if (!e || !["losing", "negative"].includes(e.v)) {
      const s = e && e.best && ["proven", "positive"].includes(e.v) ? `Best so far: ${STRUCT[e.best]}`
        : vol && vol.state === "rich" ? "Options rich: a debit spread keeps the cost down"
        : vol && vol.state === "cheap" ? "Options cheap: a single option is fine" : "";
      if (s) out += `<div class="pp-struct">${s}</div>`;
    }
    return out;
  }
  const losing = (e) => e && e.v === "losing";
  function render() {
    if (!(isSimple() || document.body.classList.contains("planopen"))) return;
    const p = G().data ? planFor(G().data) : st.plan;   // never another symbol's plan
    if (!p) { pp.innerHTML = st.err ? `<div class="warn">${esc(st.err)}</div>` : `<div class="dim">Building today's plan…</div>`; return; }
    const bc = p.bias.label === "Bullish" ? "bull" : p.bias.label === "Bearish" ? "bear" : "neu";
    const stale = st.err ? `<div class="warn" style="margin-bottom:8px">Plan not updated: ${esc(st.err)}. Showing the last plan.</div>` : "";
    const phase = `<div class="pp-phase"><span class="pill">${p.phaseName}</span>${p.minsToClose != null && p.phase !== "pre" ? `${p.minsToClose} min to the close` : ""}<span style="margin-left:auto">updated ${p.updated || ""}</span></div>`;
    const tags = `<div class="pp-tags"><span class="pp-tag ${p.regime.positive ? "pos" : "neg"}" title="${esc(p.regime.text)}">${p.regime.name}</span>
      <span class="pp-tag ${bc}">${p.bias.label}</span><span class="pp-tag neu">${p.dayType}</span>${p.vol && p.vol.state ? `<span class="pp-tag v${p.vol.state}" title="${esc(p.vol.text)}">${p.vol.label}</span>` : ""}</div>`;
    const why = p.bias.reasons.length ? `<ul class="pp-why">${p.bias.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : "";
    const em = p.emUsed != null ? `<div class="dim" style="font-size:12px;margin-top:8px">Expected move used today: <b style="color:#e5e7eb">${Math.round(p.emUsed * 100)}%</b>
      <div class="emb"><i style="width:${Math.min(100, Math.round(p.emUsed * 100))}%"></i></div></div>` : "";
    // level ladder
    const cur = planFor(G().data) ? G().data.spot : p.spot;   // live price when the chart has it
    const row = (z) => { const dd = z.price - cur; return `<div class="row ${z.price > cur ? "res" : "sup"}" title="${esc(z.behavior)}"><span class="px">${p2(z.price)}</span>${stars(z.stars)}<span class="lbl">${esc(z.label)}</span><span class="d">${dd >= 0 ? "+" : ""}${p2(dd)}</span></div>`; };
    const allz = [...p.above, ...p.below].sort((a, b) => b.price - a.price);
    const lad = `<div class="lad">${allz.filter((z) => z.price > cur).map(row).join("")}<div class="row now"><span>${p2(cur)}</span><span></span><span>Price now</span><span></span></div>${allz.filter((z) => z.price <= cur).map(row).join("")}</div>`;
    // setups
    let setups = "";
    if (["open", "mid", "last"].includes(p.phase)) {
      setups = p.setups.length ? p.setups.map((s) => {
        const stc = s.status === "active" ? "st-active" : s.status === "target hit" ? "st-target" : s.status === "stopped" ? "st-stopped" : "st-expired";
        const t = new Date(s.seen * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
        return `<div class="card ${s.status === "active" ? "" : "done"}"><div class="t"><span class="side ${s.side}">${s.side === "long" ? "▲ LONG" : "▼ SHORT"}</span>${s.kind}
          <span class="${stc}" style="margin-left:auto;font-size:12px">${s.status}</span></div>
          <div class="x">${s.why.map(esc).join(" · ")}</div>
          <div class="nums"><span>Entry <b>${p2(s.entry)}</b></span><span>Stop <b>${p2(s.stop)}</b></span><span>Target <b>${p2(s.target)}</b></span><span>R:R <b>${s.rr}</b></span><span>${t}</span></div>
          ${s.status === "active" ? edgeHtml(s.edge, p.vol) : ""}
          ${s.status === "active" ? `<div class="act">${losing(s.edge) ? "" : planBtnHtml(s)}<span class="dim" style="font-size:11.5px">target: ${esc(s.targetLabel.split(" · ")[0])}</span></div>` : ""}</div>`;
      }).join("") : `<div class="dim" style="font-size:12.5px">No setup right now. Setups appear when price tests or breaks a ★★★+ level on a 5-minute close (bounce, rejection, breakout, breakdown, flip, squeeze).</div>`;
      setups = `<div class="pp-h">Live setups <span class="q" title="Checked on every refresh using completed 5-minute bars. Each one shows where to enter, where you're wrong (stop) and the next level as the target. Reward:risk under 1 isn't shown.">?</span></div>${setups}`;
    }
    const scen = p.scenarios.map((s) => `<div class="card"><div class="t"><span class="side ${s.side}">${s.side === "long" ? "▲ IF" : s.side === "short" ? "▼ IF" : "↔ IF"}</span>${esc(s.title)}</div>
      <div class="x">${esc(s.text)}</div>
      ${s.entry != null ? `<div class="nums"><span>Entry <b>${p2(s.entry)}</b></span><span>Stop <b>${p2(s.stop)}</b></span>${s.targets.length ? `<span>Targets <b>${s.targets.map(p2).join(" → ")}</b></span>` : ""}${s.rr ? `<span>R:R <b>${s.rr}</b></span>` : ""}</div>` : ""}
      ${s.invalidation ? `<div class="nums"><span>Wrong if: ${esc(s.invalidation)}</span></div>` : ""}
      ${s.entry != null ? edgeHtml(s.edge, p.vol) : ""}
      ${s.entry != null && s.targets.length && !losing(s.edge) ? (s.rr != null && s.rr < 1
        ? `<div class="nums" style="color:#fbbf24">Reward:risk under 1 to the first target: skip it, or wait for a better entry closer to the stop.</div>`
        : `<div class="act">${planBtnHtml({ dir: s.dir, entry: s.entry, target: s.targets[0], stop: s.stop })}</div>`) : ""}</div>`).join("");
    const idea = (i) => `<div class="pp-idea">${esc(i.text)}${i.plan ? `<div style="margin-top:5px">${planBtnHtml(i.plan, "Plan it")}</div>` : ""}${i.builder ? `<div style="margin-top:5px"><button data-go="spreads">Open Spread builder</button></div>` : ""}</div>`;
    pp.innerHTML = `${stale}${phase}<div class="pp-head">${esc(p.headline)}</div>${tags}${why}${em}
      <div class="pp-h">Key levels <span class="q" title="Nearby levels merged into zones and rated 1-5 stars. Red = resistance above price, green = support below. Hover a row for how price tends to behave there.">?</span></div>${lad}
      ${setups}
      <div class="pp-h">If / then <span class="q" title="What to do if price does X. Entry, stop and targets come from the levels; 'Plan this' opens the Trade planner with them filled in.">?</span></div>${scen || '<div class="dim">No clear scenarios.</div>'}
      <div class="pp-h">Intraday ideas (0-1 DTE)</div>${p.intraday.map(idea).join("")}
      <div class="pp-h">Swing ideas (1-7 days)</div>${p.swing.map(idea).join("")}
      ${p.notes.length ? `<div class="pp-foot">${p.notes.map(esc).join("<br>")}</div>` : ""}
      <div class="pp-foot">A rules-based reading of positioning, levels and price action, not a prediction and not financial advice. Orders stay in thinkorswim.</div>`;
    pp.querySelectorAll("[data-plan]").forEach((b) => (b.onclick = () => window.tradePlan && window.tradePlan(JSON.parse(decodeURIComponent(b.dataset.plan)))));
    pp.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => window.tradeGo && window.tradeGo(b.dataset.go)));
  }
  window.planRender = render;

  // ---------------------------------------------------------------- help + welcome
  hp.innerHTML = `<button class="x" id="helpClose">✕</button>
    <h2>How to use GEX Levels</h2>
    <p>The dashboard shows where options dealers are positioned and what that usually means for price, then turns it into a plan you can trade from.
      It never places orders: you trade in thinkorswim.</p>
    <h3>Quick start (2 minutes)</h3>
    <ol>
      <li><b>Read the headline</b> at the top of the plan: what kind of day to expect (range, trend, volatile, stretched).</li>
      <li><b>Look at the key levels.</b> Red above price = resistance, green below = support. More stars = stronger level.</li>
      <li><b>Wait for price to reach a level</b> and check the If / then card for it. Live setups pop up when a ★★★+ level is tested or broken on a 5-minute close.</li>
      <li><b>Click "Plan this"</b> to see which contracts fit that move, what they cost and what you make at the target or lose at the stop.</li>
      <li><b>Place the order in thinkorswim</b> and respect the stop.</li>
    </ol>
    <h3>Simple vs Pro</h3>
    <p><b>Simple</b> shows the chart with the scored levels, today's plan and live setups. <b>Pro</b> shows every tool: all GEX levels, the GEX panel, heatmap,
      scanner, indicators, export and settings. Switch any time at the top left. In Pro, the 📋 Plan button shows the plan in place of the GEX panel.</p>
    <h3>Words in plain English</h3>
    <dl>
      <dt>GEX (gamma exposure)</dt><dd>How much stock dealers need to buy or sell as price moves, because of the options they hold. Bigger number = bigger effect on price at that strike.</dd>
      <dt>Positive gamma (cyan / above the flip)</dt><dd>Dealers buy dips and sell rips to stay hedged. Moves get absorbed: ranges, levels hold, fading the edges works better.</dd>
      <dt>Negative gamma (purple / below the flip)</dt><dd>Dealers sell into drops and buy into rallies. Moves get bigger: breaks can run, fading is risky.</dd>
      <dt>GEX flip</dt><dd>The price where the regime switches between positive and negative gamma. One of the most important lines of the day.</dd>
      <dt>Call wall / Put wall</dt><dd>The strikes with the most call and put gamma. Price often stalls near them; a clean break through one can move fast.</dd>
      <dt>Expected move</dt><dd>How far options are pricing the stock to move today (or this week), from the at-the-money straddle. About two thirds of days stay inside it.</dd>
      <dt>Expected move used</dt><dd>How much of today's expected move price has already covered. Above ~100% in positive gamma, moves tend to fade.</dd>
      <dt>VWAP</dt><dd>The average price paid today, weighted by volume. Above it buyers are in control; below it, sellers.</dd>
      <dt>Stars</dt><dd>Level strength 1-5: the GEX size at that price, how many other levels sit there (walls, expected move, prior day's high/low, VWAP), and how that kind of level has held in your level log.</dd>
      <dt>Pin / max pain</dt><dd>For options expiring today: the strike with the most open interest near price, and the price where expiring options are worth the least. Price often drifts toward them late in the day in positive gamma.</dd>
      <dt>R:R (reward to risk)</dt><dd>Distance to the target divided by distance to the stop. 2.0 means you aim to make twice what you risk.</dd>
      <dt>Expectancy (edge)</dt><dd>The average result per trade in units of risk (R), counting winners and losers. +0.3R means that on average you made 30% of what you risked per trade. This decides whether a setup makes money, not the win rate.</dd>
      <dt>Options rich / fair / cheap</dt><dd>Compares implied volatility (the move options are priced for) with the move the stock has actually been making lately. Rich: options are pricey, so single options need a fast move and spreads usually fit better. Cheap: buying options is favored.</dd>
      <dt>Dealers: standard / flow</dt><dd>Standard assumes dealers are long calls and short puts (what most GEX sites show). Flow adjusts that with the bought/sold flow the app has recorded.</dd>
      <dt>Charm</dt><dd>Option deltas change as time passes, so dealers keep re-hedging even when price doesn't move. Strongest on expiration day: steady dealer buying or selling into the close. Trade → ⑨ Dealer greeks.</dd>
      <dt>Vanna</dt><dd>Option deltas change when implied volatility changes. When IV drops (after an event, or in a calm grind higher), vanna often forces dealers to buy.</dd>
      <dt>Gamma roll-off</dt><dd>The share of gamma that expires with the nearest expiration. When it's big (often before monthly OPEX), walls get weaker once it expires.</dd>
      <dt>Skew</dt><dd>How much more downside puts cost than upside calls (25-delta put IV minus call IV). High skew = traders paying up for protection. Trade → ⑩ IV skew.</dd>
      <dt>Term structure</dt><dd>At-the-money IV by expiration. Normally later expirations cost more; "inverted" (near-term higher) means the market expects a big move soon.</dd>
    </dl>
    <h3>More tools</h3>
    <ul>
      <li><b>🎯 Opportunities</b> (top bar): your watchlist scanned for the strongest call/put trades, ranked, with strike, expiration, entry, targets, stop and an estimated win probability (the lower of the setup's measured track record and the odds implied by the option's price). It can also scan the day's top movers that aren't on your watchlist. Plays a sound when a new trade qualifies.</li>
      <li><b>Futures</b> (top bar, Pro): today's SPX/SPY levels in /ES prices and NDX/QQQ levels in /NQ prices (same for MES / MNQ), with copy-ready thinkorswim and TradingView scripts.</li>
      <li><b>Risk chip</b> (top bar): set a maximum daily loss and number of trades. It turns amber near a limit and shows a red banner with a sound when you hit one. It only warns; it never blocks orders.</li>
      <li><b>Trade → ⑧ Journal</b>: your real fills from your broker, paired into trades, with the gamma regime, flip distance, setup and IV at entry, rule checks, notes and P/L stats.</li>
    </ul>
    <h3>The live setups</h3>
    <ul>
      <li><b>Bounce / Rejection</b>: price tests a strong level and closes back away from it, in positive gamma (levels tend to hold).</li>
      <li><b>Breakout / Breakdown</b>: a 5-minute close through a strong level on above-average volume. Strongest in negative gamma.</li>
      <li><b>Flip reclaim / loss</b>: price crosses the GEX flip, so the regime is changing.</li>
      <li><b>Squeeze fired</b>: volatility was compressed and just released; momentum gives the direction.</li>
    </ul>
    <p>Each setup shows entry, stop (where the idea is wrong) and target (the next level). Status updates to <i>target hit</i>, <i>stopped</i> or <i>expired</i> as price moves.</p>
    <h3>The track record (Edge tab)</h3>
    <ul>
      <li>Every setup is scored automatically: each finished day is replayed with the levels saved that morning, and setups you saw live are saved with their real option prices.</li>
      <li>Each setup card shows its record: <b>✅ Proven edge</b> (positive with at least 20 signals), <b>⛔ Losing</b> (the "Plan this" button is removed), or how many signals it still needs.</li>
      <li>Trade → ⑦ Edge shows win rate, average win and loss, expectancy, the 90% range, the worst result, and which option structure has worked best.</li>
      <li>It builds up from the days the dashboard runs. Past results don't guarantee future ones.</li>
    </ul>
    <h3>Good habits</h3>
    <ul>
      <li>Trade the edges, not the middle of the range.</li>
      <li>Decide the stop before entering; size so a stop is a small part of your account.</li>
      <li>In negative gamma, wait for the 5-minute close through a level instead of guessing.</li>
      <li>Check for events (⚡) before holding options overnight: implied volatility drops after them.</li>
    </ul>
    <p class="dim">Everything here is an estimate from options data and price action. It is not financial advice.</p>`;
  $("helpClose").onclick = () => hp.classList.remove("open");

  wl.innerHTML = `<div class="box"><h2>Welcome to GEX Levels</h2>
    <p>This dashboard reads options positioning and turns it into a plan for the day:</p>
    <ul><li><b>Key levels</b> rated 1-5 stars, support in green and resistance in red</li>
      <li><b>A game plan</b> in plain English: what kind of day to expect, the bias, and if/then scenarios</li>
      <li><b>Live setups</b> with entry, stop, target and a one-click trade plan</li></ul>
    <p><b>Simple mode</b> shows just that. <b>Pro mode</b> adds every tool and setting. You can switch at the top left any time, and the <b>?</b> button explains everything.</p>
    <div class="btns"><button class="primary" id="wSimple">Start in Simple mode</button><button id="wPro">Use Pro mode</button></div></div>`;
  $("wSimple").onclick = () => { wl.classList.remove("open"); store.set("welcomed", true); setUi("simple"); };
  $("wPro").onclick = () => { wl.classList.remove("open"); store.set("welcomed", true); setUi("pro"); };

  // ---------------------------------------------------------------- start
  const mode = store.get("uiMode", "simple");
  document.body.classList.toggle("simple", mode === "simple");
  $("mSimple").classList.toggle("on", mode === "simple"); $("mPro").classList.toggle("on", mode !== "simple");
  if (store.get("planOpen", false)) { document.body.classList.add("planopen"); planBtn.classList.add("on"); }
  if (!store.get("welcomed", false)) wl.classList.add("open");
})();
