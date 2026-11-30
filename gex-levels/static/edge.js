// ⑦ Edge tab: which setups have actually made money, plus the volatility check.
"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const E = { data: null, err: null, scope: "symbol", open: {}, timer: null, busy: false };
  const css = `
  .ed-top { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin: 4px 0 10px; }
  .ed-top h4 { margin: 0; }
  .ed-sw { display: inline-flex; border: 1px solid var(--line); border-radius: 7px; overflow: hidden; }
  .ed-sw button { border: 0; border-radius: 0; padding: 4px 10px; background: transparent; color: var(--muted); }
  .ed-sw button.on { background: #0e3a4a; color: #e0f2fe; }
  .ed-vol { border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; margin-bottom: 12px; background: #111520; }
  .ed-vol .h { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
  .ed-vol .lab { font-size: 16px; font-weight: 700; }
  .ed-vol .bar { position: relative; height: 8px; border-radius: 4px; margin: 10px 0 4px;
    background: linear-gradient(90deg, #22c55e 0%, #22c55e 28%, #64748b 28%, #64748b 50%, #f59e0b 50%, #f59e0b 100%); }
  .ed-vol .bar i { position: absolute; top: -4px; width: 3px; height: 16px; background: #f8fafc; border-radius: 2px; }
  .ed-vol .scale { display: flex; justify-content: space-between; font-size: 11px; color: var(--muted); }
  .vrich { color: #fbbf24; } .vcheap { color: #4ade80; } .vfair { color: #cbd5e1; }
  .ed-sum { color: #cbd5e1; margin: 2px 0 8px; font-size: 13px; }
  .ed-tbl { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  .ed-tbl th { text-align: left; color: var(--muted); font-weight: 600; padding: 5px 7px; border-bottom: 1px solid var(--line); white-space: nowrap; }
  .ed-tbl td { padding: 6px 7px; border-bottom: 1px solid #1b2029; white-space: nowrap; }
  .ed-tbl tr.click { cursor: pointer; } .ed-tbl tr.click:hover td { background: #141a26; }
  .ed-tbl td.num { text-align: right; font-variant-numeric: tabular-nums; }
  .vd { font-weight: 700; padding: 1px 7px; border-radius: 5px; font-size: 11.5px; }
  .vd-proven { background: #14532d; color: #bbf7d0; } .vd-losing { background: #7f1d1d; color: #fecaca; }
  .vd-positive { background: #1a3a2a; color: #86efac; } .vd-negative { background: #3b2a10; color: #fcd34d; } .vd-data { background: #1e293b; color: #94a3b8; }
  .pos { color: #4ade80; } .neg { color: #f87171; }
  .ed-det { background: #0d1219; padding: 8px 10px 12px !important; white-space: normal !important; }
  .ed-det h5 { margin: 8px 0 4px; font-size: 12px; color: #cbd5e1; }
  .ed-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 10px; }
  .ed-note { color: var(--muted); font-size: 12px; line-height: 1.55; margin-top: 10px; }
  .ed-prog { height: 6px; background: #1e293b; border-radius: 3px; overflow: hidden; margin: 6px 0; max-width: 360px; }
  .ed-prog i { display: block; height: 100%; background: #22d3ee; }`;
  const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);

  const pct = (v) => (v == null ? "–" : Math.round(v * 100) + "%");
  const rr = (v) => (v == null ? "–" : `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${v > 0 ? "+" : ""}${v.toFixed(2)}R</span>`);
  const money = (v) => (v == null ? "–" : `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${v < 0 ? "−" : "+"}$${Math.abs(v).toFixed(0)}</span>`);
  const vd = (x) => `<span class="vd vd-${x.v}">${x.v === "proven" ? "✅ " : x.v === "losing" ? "⛔ " : ""}${esc(x.label)}</span>`;
  const vdShort = (x) => `<span class="vd vd-${x.v}" title="${esc(x.label)}">${{ proven: "✅ Proven", losing: "⛔ Losing", positive: "+ so far", negative: "− so far" }[x.v] || `${x.n}/${E.data ? E.data.minN : 20}`}</span>`;
  const STRUCT = { long: "Single option", debit: "Debit spread", credit: "Credit spread" };
  window.EDGE_STRUCT = STRUCT;

  async function load() {
    if (E.busy) return;
    E.busy = true;
    try {
      const sym = typeof symbol !== "undefined" ? symbol : "QQQ";
      const r = await fetch(`/api/edge?${new URLSearchParams({ symbol: sym, days: $("days").value })}`);
      const d = await r.json();
      if (!r.ok || d.error) throw new Error(d.error || r.statusText);
      E.data = d; E.err = null;
    } catch (e) { E.err = e.message; }
    E.busy = false;
    clearTimeout(E.timer);
    if (E.data && E.data.job && E.data.job.running) E.timer = setTimeout(async () => { await load(); if (window.tradeRerender) window.tradeRerender(); else paint(); }, 3000);   // replay in progress
  }
  function volHtml(v) {
    if (!v) return "";
    if (!v.state) return `<div class="ed-vol"><div class="h"><span class="lab">Volatility check</span></div><div class="dim">${esc(v.text)}</div></div>`;
    const pos = Math.max(0, Math.min(100, ((v.ratio - 0.5) / 1.5) * 100));   // scale 0.5x .. 2.0x
    return `<div class="ed-vol"><div class="h"><span class="lab v${v.state}">${esc(v.label)}</span>
        <span class="dim">Implied volatility <b style="color:#e5e7eb">${pct(v.iv)}</b> vs expected from recent moves <b style="color:#e5e7eb">${pct(v.rv)}</b>
        · ratio <b style="color:#e5e7eb">${v.ratio.toFixed(2)}×</b></span></div>
      <div class="bar"><i style="left:calc(${pos}% - 1px)"></i></div>
      <div class="scale"><span>0.5× cheap</span><span>0.85×</span><span>1.25×</span><span>2× rich</span></div>
      <div style="margin-top:6px;color:#cbd5e1;font-size:12.5px">${esc(v.text)}</div>
      <div class="dim" style="font-size:11.5px;margin-top:4px">Expected = blend of the last 5, 10 and 20 days' daily moves (${pct(v.rv5)} 5-day, ${pct(v.rv20)} 20-day).
        Implied = at-the-money options of the first expiration at least a day out.</div></div>`;
  }
  function brTable(rows) {
    if (!rows || !rows.length) return '<div class="dim">–</div>';
    return `<table class="ed-tbl"><thead><tr><th></th><th>Signals</th><th>Win</th><th>Expectancy</th><th></th></tr></thead><tbody>
      ${rows.map((x) => `<tr><td>${esc(x.k)}</td><td class="num">${x.n}</td><td class="num">${pct(x.win)}</td><td class="num">${rr(x.exp)}</td><td>${vdShort(x)}</td></tr>`).join("")}</tbody></table>`;
  }
  function optTable(o, minN) {
    const ks = ["long", "debit", "credit"].filter((k) => (o || {})[k]);
    if (!ks.length) return `<div class="dim">No option results yet. They come from setups the plan showed you live (with the real quotes at that moment).</div>`;
    return `<table class="ed-tbl"><thead><tr><th>Structure</th><th>Signals</th><th>Win</th><th>Avg result</th><th>Avg risk</th><th>Return on risk</th><th></th></tr></thead><tbody>
      ${ks.map((k) => { const x = o[k]; return `<tr><td>${STRUCT[k]}</td><td class="num">${x.n}</td><td class="num">${pct(x.win)}</td><td class="num">${money(x.avgPnl)}</td>
        <td class="num">$${x.avgRisk.toFixed(0)}</td><td class="num"><span class="${x.exp > 0 ? "pos" : "neg"}">${x.exp > 0 ? "+" : ""}${Math.round(x.exp * 100)}%</span></td>
        <td>${x.n < minN ? `<span class="vd vd-data">${x.n}/${minN}</span>` : vd(x)}</td></tr>`; }).join("")}</tbody></table>
      <div class="dim" style="font-size:11.5px;margin-top:4px">Per 1 contract / 1 spread. Bought at the ask, sold at the bid, same spread paid again to close; commissions not included.</div>`;
  }
  function paint() {
    const el = $("tBody");
    if (!el || window.TRADE_TAB !== "edge") return;
    if (E.err) { el.innerHTML = `<div class="warn">${esc(E.err)}</div>`; return; }
    const d = E.data;
    if (!d) { el.innerHTML = `<div class="dim">Loading the edge tracker…</div>`; return; }
    const rep = E.scope === "all" ? d.pooled : d.report;
    const job = d.job || {};
    const prog = job.running ? `<div class="dim">Replaying saved days: ${job.done} of ${job.total}…</div><div class="ed-prog"><i style="width:${job.total ? Math.round(100 * job.done / job.total) : 0}%"></i></div>` : "";
    const scope = `<div class="ed-sw"><button data-sc="symbol" class="${E.scope === "symbol" ? "on" : ""}">${esc((d.symbol || "").split(" ")[0])}</button>
      <button data-sc="all" class="${E.scope === "all" ? "on" : ""}" title="${esc((d.pooledSymbols || []).join(", "))}">All symbols</button></div>`;
    const sum = rep.signals
      ? `${rep.signals} signals over ${rep.days} trading day${rep.days === 1 ? "" : "s"} (${rep.first} to ${rep.last}) · overall ${rr(rep.overall.exp)} per signal, ${pct(rep.overall.win)} winners · ${rep.optionSignals} with option results`
        + (rep.approx ? ` · ${rep.approx} from older saved days (approximate levels)` : "")
      : `No scored signals yet.${d.snapshots ? "" : " The tracker replays the levels the dashboard saved each morning: keep it running during market hours and results start after the first full day."}`;
    const rows = rep.types.map((t) => {
      const best = t.bestStructure && t.v !== "losing" ? STRUCT[t.bestStructure] : "–";
      const open = E.open[t.type];
      const main = `<tr class="click" data-ty="${t.type}"><td>${open ? "▾" : "▸"} <b>${esc(t.name)}</b></td><td class="num">${t.n}</td><td class="num">${pct(t.win)}</td>
        <td class="num">${t.avgWin == null ? "–" : rr(t.avgWin)}</td><td class="num">${t.avgLoss == null ? "–" : rr(t.avgLoss)}</td><td class="num"><b>${t.n ? rr(t.exp) : "–"}</b></td>
        <td class="num">${t.lo != null ? `${t.lo.toFixed(2)} to ${t.hi.toFixed(2)}` : "–"}</td><td class="num">${t.n ? rr(t.worst) : "–"}</td>
        <td>${vd(t)}${t.fading ? ' <span class="vd vd-negative" title="The last 20 signals averaged below zero">fading lately</span>' : ""}</td><td>${best}</td></tr>`;
      if (!open) return main;
      const br = t.breakdown || {};
      return main + `<tr><td colspan="10" class="ed-det">
        ${t.n ? `<div class="dim" style="font-size:12px">Hit the target ${pct(t.target)} · stopped ${pct(t.stopped)} · closed at 90 minutes or the session end ${pct(1 - t.target - t.stopped)} · last 20 signals ${rr(t.recent)} per signal</div>` : ""}
        <div class="ed-grid">${Object.keys(br).map((k) => `<div><h5>By ${k.toLowerCase()}</h5>${brTable(br[k])}</div>`).join("")}</div>
        <h5>Option structures</h5>${optTable(t.options, d.minNOpt)}</td></tr>`;
    }).join("");
    const fmtT = (s) => new Date(s.time * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    const recent = (rep.recent || []).slice(0, 25).map((s) => `<tr><td>${fmtT(s)}</td>${E.scope === "all" ? `<td>${esc(s.symbol)}</td>` : ""}<td>${esc((window.EDGE_TYPES || {})[s.type] || s.type)}</td>
      <td class="num">${s.level != null ? (+s.level).toFixed(2) : "–"}</td><td class="num">${s.entry.toFixed(2)} / ${s.stop.toFixed(2)} / ${(+s.target).toFixed(2)}</td>
      <td>${esc(s.result)}</td><td class="num">${rr(s.R)}</td>
      <td class="num">${s.options ? ["long", "debit", "credit"].map((k) => (s.options[k] ? money(s.options[k].pnl) : "–")).join(" · ") : '<span class="dim">–</span>'}</td></tr>`).join("");
    el.innerHTML = `<div class="ed-top"><h4>Edge tracker: which setups have made money</h4>${scope}<div class="spacer"></div>${d.demo ? '<span class="vd vd-data">sample data</span>' : ""}</div>
      ${volHtml(d.vol)}${prog}<div class="ed-sum">${sum}</div>
      <div style="overflow-x:auto"><table class="ed-tbl"><thead><tr><th>Setup (click for details)</th><th>Signals</th><th>Win</th><th>Avg win</th><th>Avg loss</th><th>Expectancy</th>
        <th title="90% range for the true expectancy, from the spread of results">90% range</th><th>Worst</th><th>Verdict</th><th>Best structure</th></tr></thead><tbody>${rows}</tbody></table></div>
      <h4 style="margin:16px 0 6px">Latest signals</h4>
      <div style="overflow-x:auto"><table class="ed-tbl"><thead><tr><th>When</th>${E.scope === "all" ? "<th>Symbol</th>" : ""}<th>Setup</th><th>Level</th><th>Entry / stop / target</th><th>Result</th><th>R</th>
        <th>Option $ (single · debit · credit)</th></tr></thead><tbody>${recent || '<tr><td colspan="8" class="dim">None yet.</td></tr>'}</tbody></table></div>
      <details class="ed-note"><summary><b>How this works</b></summary>
        <p><b>Signals.</b> Every finished day, the levels the dashboard saved that morning are replayed bar by bar with the same rules the live setups use. Only bars after the levels were saved count, so nothing from later in the day leaks in. Setups the plan showed you live are saved too, with the real option quotes at that moment.</p>
        <p><b>Result.</b> Same rule as the live setup cards: target or stop, whichever a 5-minute bar touches first (a bar touching both counts as stopped); otherwise closed at the close of the 18th bar (90 minutes) or at the end of the session.
          R = result in units of risk (entry to stop): +2R means you made twice what you risked, −1R means the stop was hit.</p>
        <p><b>Expectancy</b> = average R per signal, the number that decides whether a setup makes money. Win rate alone can mislead: a setup that wins 80% of the time can still lose money if the losses are bigger than the wins.</p>
        <p><b>Verdicts.</b> At least ${d.minN} signals are needed. <i>Proven edge</i>: the whole 90% range is above zero. <i>Losing</i>: the whole range is below zero. Otherwise <i>positive / negative so far</i>: not enough evidence yet either way. <i>Fading lately</i>: proven overall, but the last 20 signals averaged below zero.</p>
        <p><b>Option structures</b> (live signals only): a single option at the money, a debit spread from the money to the target, and a credit spread sold beyond the stop, in the first expiration that has at least an hour left (0DTE when it does). The exit value is estimated with each contract's implied volatility from the signal.</p>
        <p><b>Limits.</b> Results only cover days the dashboard was running, and older saved days have fewer levels (marked approximate). Past results don't guarantee future ones. Not financial advice.</p></details>`;
    el.querySelectorAll("[data-sc]").forEach((b) => (b.onclick = () => { E.scope = b.dataset.sc; (window.tradeRerender || paint)(); }));
    el.querySelectorAll("tr[data-ty]").forEach((tr) => (tr.onclick = () => { E.open[tr.dataset.ty] = !E.open[tr.dataset.ty]; (window.tradeRerender || paint)(); }));
  }
  window.EDGE_TYPES = { "Bounce|long": "Bounce (long)", "Rejection|short": "Rejection (short)", "Breakout|long": "Breakout (long)",
    "Breakdown|short": "Breakdown (short)", "Flip reclaim|long": "Flip reclaim (long)", "Flip loss|short": "Flip loss (short)",
    "Squeeze fired|long": "Squeeze up (long)", "Squeeze fired|short": "Squeeze down (short)" };
  window.edgeLoad = async () => { await load(); paint(); };
  window.edgeRender = paint;
  window.edgeReset = () => { E.data = null; E.err = null; clearTimeout(E.timer); };
  window.edgeStop = () => clearTimeout(E.timer);
})();
