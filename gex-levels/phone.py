"""Phone access: lets your phone open the dashboard over your home Wi-Fi or Tailscale.

Off unless the app is started with --phone (start-phone.bat). When on:
  * the PC itself (127.0.0.1 / localhost) works as before, no code needed
  * any other device must enter a private access code once; the phone then keeps a cookie
  * wrong codes are rate limited per device (8 tries, then a 15 minute lock)
  * deleting phone_access.json (or "Sign out all phones" on the PC) makes a new code and signs every phone out
The dashboard stays read-only either way: nothing here can place, change or cancel orders.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path

from flask import jsonify, redirect, request

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I/L
COOKIE = "gex_phone"
MAX_FAILS, LOCK_SECONDS = 8, 15 * 60
LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
PUBLIC_PATHS = {"/manifest.webmanifest", "/static/icon-192.png", "/static/icon-512.png", "/static/icon-180.png", "/favicon.ico"}


def norm(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch in ALPHABET)


def pretty(code: str) -> str:
    c = norm(code)
    return f"{c[:4]}-{c[4:]}" if len(c) == 8 else c


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(8))


class PhoneAccess:
    def __init__(self, path: Path, port: int = 8050, enabled: bool = False):
        self.path, self.port, self.enabled = Path(path), port, False
        self._lock = threading.Lock()
        self.fails: dict[str, list] = {}   # ip -> [count, locked_until]
        self.code = None
        if enabled:
            self.enable()

    def enable(self, port: int | None = None):
        if port:
            self.port = port
        self.code = self._load()
        self.enabled = True

    # ------------------------------------------------------------------ code
    def _load(self) -> str:
        try:
            c = norm(json.loads(self.path.read_text()).get("code", ""))
            if len(c) == 8:
                return c
        except Exception:  # noqa: BLE001 - missing or damaged file: make a new code
            pass
        return self.reset()

    def reset(self) -> str:
        with self._lock:
            self.code = new_code()
            self.path.write_text(json.dumps({"code": pretty(self.code),
                                             "note": "Phone access code for GEX Levels. Delete this file to make a new code "
                                                     "and sign out every phone."}, indent=2))
            self.fails.clear()
            return self.code

    def token(self) -> str:
        return hmac.new(self.code.encode(), b"gex-phone-v1", hashlib.sha256).hexdigest()

    # ------------------------------------------------------------------ addresses
    def addresses(self) -> list[dict]:
        """Addresses a phone can use: home network (Wi-Fi/Ethernet) first, then Tailscale."""
        ips = []
        try:   # the address used for the internet (no packet is sent)
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.2)
            s.connect(("8.8.8.8", 80))
            ips.append(s.getsockname()[0])
            s.close()
        except OSError:
            pass
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ips.append(info[4][0])
        except OSError:
            pass
        try:   # Tailscale CLI, if installed
            out = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=2)
            ips += [x.strip() for x in out.stdout.split() if x.strip()]
        except (OSError, subprocess.SubprocessError):
            pass
        seen, out = set(), []
        ts_net = ipaddress.ip_network("100.64.0.0/10")
        for ip in ips:
            try:
                a = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if ip in seen or a.is_loopback or a.is_link_local:
                continue
            seen.add(ip)
            if a in ts_net:
                kind = "Tailscale (anywhere)"
            elif a.is_private:
                kind = "Same Wi-Fi"
            else:
                continue   # never suggest a public address
            out.append({"kind": kind, "ip": ip, "url": f"http://{ip}:{self.port}/"})
        out.sort(key=lambda x: x["kind"] != "Same Wi-Fi")
        return out

    # ------------------------------------------------------------------ request guard
    def is_local(self) -> bool:
        return (request.remote_addr or "") in LOOPBACK

    def _host_ok(self) -> bool:
        host = (request.host or "").lower()
        host = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0]
        return host in LOCAL_HOSTS

    def _locked(self, ip: str) -> int:
        f = self.fails.get(ip)
        return max(0, int(f[1] - time.time())) if f and f[1] > time.time() else 0

    def _fail(self, ip: str):
        with self._lock:
            f = self.fails.setdefault(ip, [0, 0])
            f[0] += 1
            if f[0] >= MAX_FAILS:
                f[0], f[1] = 0, time.time() + LOCK_SECONDS

    def _check(self, code: str) -> bool:
        return bool(self.code) and hmac.compare_digest(norm(code), self.code)

    def _signed_in(self, resp, ip):
        with self._lock:
            self.fails.pop(ip, None)
        resp.set_cookie(COOKIE, self.token(), max_age=400 * 24 * 3600, httponly=True, samesite="Lax")
        return resp

    def guard(self):
        ip = request.remote_addr or ""
        if ip in LOOPBACK:
            # the PC itself; the Host check stops other websites from reading the dashboard (DNS rebinding)
            if not self._host_ok():
                return "Open the dashboard at http://127.0.0.1:%d/" % self.port, 403
            # a POST from another website (cross-site form) is refused; the page's own requests pass
            origin = request.headers.get("Origin")
            if request.method == "POST" and origin and origin != "null":
                oh = origin.split("://", 1)[-1].lower()
                oh = oh[1:oh.index("]")] if oh.startswith("[") and "]" in oh else oh.rsplit(":", 1)[0]
                if oh not in LOCAL_HOSTS:
                    return "Cross-site request refused.", 403
            return None
        if not self.enabled:
            return "Phone access is off. Start the dashboard with start-phone.bat.", 403
        if request.path in PUBLIC_PATHS:
            return None
        tok = request.cookies.get(COOKIE, "")
        if tok and hmac.compare_digest(tok, self.token()):
            return None
        api = request.path.startswith("/api/")
        wait = self._locked(ip)
        given = request.args.get("code") or (request.form.get("code") if request.method == "POST" else None)
        if given is not None and not wait:
            if self._check(given):
                return self._signed_in(redirect("/", code=303), ip)
            self._fail(ip)
            wait = self._locked(ip)
            msg = (f"Too many wrong codes. Try again in {max(1, round(wait / 60))} minutes." if wait
                   else "That code is not right. It is shown on your PC.")
        elif wait:
            msg = f"Too many wrong codes. Try again in {max(1, round(wait / 60))} minutes."
        else:
            msg = ""
        if api:
            return jsonify({"error": "This device isn't signed in. Reload the page and enter the access code."}), 401
        return login_page(msg), (429 if wait else 401)

    def install(self, app):
        app.before_request(self.guard)

        @app.route("/__login", methods=["POST"])
        def _login():   # only reached by the PC itself (other devices are handled in guard)
            return redirect("/", code=303)

        @app.route("/api/phone")
        def _phone_info():
            if not self.is_local():
                return jsonify({"local": False, "enabled": self.enabled})
            if not self.enabled:
                return jsonify({"local": True, "enabled": False})
            addrs = self.addresses()
            for a in addrs:
                a["link"] = f"{a['url']}?code={pretty(self.code)}"
                a["qr"] = qr_svg(a["link"])
            return jsonify({"local": True, "enabled": True, "code": pretty(self.code), "addresses": addrs, "port": self.port})

        @app.route("/api/phone/reset", methods=["POST"])
        def _phone_reset():
            if not self.is_local() or not self.enabled:
                return jsonify({"error": "only from the PC"}), 403
            self.reset()
            return _phone_info()

    def banner(self) -> str:
        if not self.enabled:
            return ""
        lines = ["", "Phone access is ON. On your phone, open one of these (or scan the QR code from the Phone button on the dashboard):"]
        addrs = self.addresses()
        for a in addrs:
            lines.append(f"  {a['kind']:<22} {a['url']}?code={pretty(self.code)}")
        if not addrs:
            lines.append("  (no network address found: is the PC connected to Wi-Fi/Ethernet or Tailscale?)")
        lines += [f"Access code: {pretty(self.code)}   (delete phone_access.json to change it and sign out every phone)",
                  "If Windows asks about the firewall, allow Python on PRIVATE networks only.", ""]
        return "\n".join(lines)


def qr_svg(text: str) -> str | None:
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathFillImage, box_size=8, border=2)
    svg = img.to_string(encoding="unicode")
    return svg[svg.index("<svg"):] if "<svg" in svg else svg


def login_page(msg: str = "") -> str:
    err = f'<p class="err">{msg}</p>' if msg else ""
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#0f1115"><title>GEX Levels · sign in</title>
<style>body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#0f1115;color:#d7dbe3;
font:16px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}}.b{{width:min(360px,90vw);background:#161a21;border:1px solid #262b35;
border-radius:12px;padding:22px}}h1{{font-size:20px;margin:0 0 6px}}h1 span{{color:#22d3ee}}p{{color:#9aa3b2;margin:6px 0 14px;font-size:14.5px}}
input{{width:100%;box-sizing:border-box;font-size:22px;letter-spacing:3px;text-transform:uppercase;padding:10px 12px;border-radius:8px;
border:1px solid #334155;background:#0b0d11;color:#fff;text-align:center}}button{{width:100%;margin-top:12px;padding:11px;font-size:16px;
border-radius:8px;border:0;background:#0e7490;color:#fff;font-weight:600}}.err{{color:#fca5a5}}</style></head>
<body><form class="b" method="post" action="/__login"><h1>GEX<span>Levels</span></h1>
<p>Enter the access code shown on your PC (Phone button on the dashboard, or the black window where the dashboard is running).</p>{err}
<input name="code" autocomplete="one-time-code" autocapitalize="characters" spellcheck="false" placeholder="XXXX-XXXX" required autofocus>
<button type="submit">Open dashboard</button></form></body></html>"""
