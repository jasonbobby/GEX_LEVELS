// "Phone" button on the PC: shows the link / QR code a phone uses to open the dashboard.
"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const css = `
  #phoneBtn.on { border-color: #22c55e; color: #4ade80; }
  #phonePanel { position: fixed; inset: 0; background: rgba(0,0,0,.6); z-index: 70; display: none; align-items: center; justify-content: center; }
  #phonePanel.open { display: flex; }
  #phonePanel .box { width: 640px; max-width: 94vw; max-height: 92vh; overflow: auto; background: #111827; border: 1px solid var(--line); border-radius: 12px; padding: 20px 22px; position: relative; }
  #phonePanel h2 { margin: 0 0 6px; font-size: 18px; }
  #phonePanel p, #phonePanel li { color: #cbd5e1; font-size: 13px; line-height: 1.55; }
  #phonePanel .x { position: absolute; top: 12px; right: 14px; }
  #phonePanel .code { font: 700 26px/1.2 Consolas, "Cascadia Mono", monospace; letter-spacing: 3px; color: #f8fafc; }
  #phonePanel .addrs { display: flex; gap: 14px; flex-wrap: wrap; margin: 10px 0; }
  #phonePanel .addr { border: 1px solid var(--line); border-radius: 10px; padding: 10px; background: #0b0f17; flex: 1; min-width: 230px; }
  #phonePanel .addr .k { font-weight: 700; color: #e2e8f0; margin-bottom: 6px; }
  #phonePanel .addr .qr { background: #fff; border-radius: 6px; padding: 6px; width: 180px; height: 180px; }
  #phonePanel .addr .qr svg { width: 100%; height: 100%; display: block; }
  #phonePanel .addr .u { font: 12px Consolas, monospace; color: #93c5fd; word-break: break-all; margin-top: 6px; }
  #phonePanel .warn2 { color: #fde68a; font-size: 12.5px; }`;
  const st = document.createElement("style"); st.textContent = css; document.head.appendChild(st);

  const btn = document.createElement("button");
  btn.id = "phoneBtn"; btn.textContent = "📱 Phone"; btn.title = "Open this dashboard on your phone"; btn.style.display = "none";
  const help = $("helpBtn");
  (help || document.querySelector("header .spacer")).before(btn);
  const pnl = document.createElement("div"); pnl.id = "phonePanel"; document.body.appendChild(pnl);
  let info = null;

  async function load() {
    try { const r = await fetch("/api/phone"); info = await r.json(); } catch (e) { info = null; }
    btn.style.display = info && info.local ? "" : "none";   // only on the PC itself
    btn.classList.toggle("on", !!(info && info.enabled));
    btn.title = info && info.enabled ? "Phone access is on: show the QR code" : "Open this dashboard on your phone";
  }
  function render() {
    if (!info) return;
    let body;
    if (!info.enabled) {
      body = `<h2>Use the dashboard on your phone</h2>
        <p>Phone access is <b>off</b>. To turn it on:</p>
        <ol><li>Close the black window where the dashboard is running (or press Ctrl+C in it).</li>
          <li>Double-click <b>start-phone.bat</b> in the dashboard folder.</li>
          <li>If Windows asks about the firewall, allow Python on <b>Private networks</b> only.</li>
          <li>Click this 📱 Phone button again and scan the QR code with your phone's camera.</li></ol>
        <p>Your phone needs to be on the same Wi-Fi as this PC, or have <b>Tailscale</b> installed (free) to use it anywhere. See docs/USER_GUIDE.md.</p>`;
    } else {
      const addrs = info.addresses || [];
      body = `<h2>Open the dashboard on your phone</h2>
        <p>Scan a code with your phone's camera. The first time, the link signs your phone in; after that just open the same address.</p>
        <div class="addrs">${addrs.map((a) => `<div class="addr"><div class="k">${esc(a.kind)}</div>
          ${a.qr ? `<div class="qr">${a.qr}</div>` : ""}<div class="u">${esc(a.link)}</div></div>`).join("")
          || `<div class="warn2">No network address found. Is this PC connected to Wi-Fi / Ethernet, or is Tailscale running?</div>`}</div>
        <p>Access code (if the phone asks): <span class="code">${esc(info.code)}</span></p>
        <ul><li><b>Same Wi-Fi</b> works at home. <b>Tailscale</b> works from anywhere, private and encrypted (install it on this PC and your phone, same account). If Tailscale isn't listed, it isn't running on this PC.</li>
          <li>Never forward this port on your router or use it on public Wi-Fi without Tailscale.</li>
          <li>Add it to your home screen: iPhone Safari → Share → Add to Home Screen. Android Chrome → ⋮ → Add to Home screen. On iPhone, the home-screen app asks for the code once.</li>
          <li>The PC must stay on with this dashboard running. The phone view is read-only like here: orders stay in thinkorswim.</li></ul>
        <p class="warn2">Lost a phone, or shared the code by mistake? <button id="phoneReset">Sign out all phones (new code)</button></p>`;
    }
    pnl.innerHTML = `<div class="box"><button class="x" id="phoneClose">✕</button>${body}</div>`;
    $("phoneClose").onclick = () => pnl.classList.remove("open");
    const rb = $("phoneReset");
    if (rb) rb.onclick = async () => {
      if (!window.confirm("Make a new access code? Every phone will need to scan the new QR code or enter the new code.")) return;
      try { const r = await fetch("/api/phone/reset", { method: "POST" }); const d = await r.json(); if (!d.error) { info = d; render(); } } catch (e) {}
    };
  }
  btn.onclick = async () => { await load(); render(); pnl.classList.add("open"); };
  pnl.addEventListener("click", (e) => { if (e.target === pnl) pnl.classList.remove("open"); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") pnl.classList.remove("open"); });
  load();
})();
