"""GEX levels in futures prices: SPX/SPY levels on ES and MES, NDX/QQQ levels on NQ and MNQ.

Index options (SPX, NDX) are converted with the BASIS: futures price minus index price, a point offset.
ETF options (SPY, QQQ) are converted with the RATIO: futures price / ETF price.

The cash index and the ETFs only trade normal hours in a way that keeps the basis meaningful. Overnight and
pre-market the index price is stale, so the basis would be wrong. The offset is therefore measured during the
regular session and saved; outside it, the last saved offset is used (and shown with its time).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

PAIRS = {
    # future: (micro, [(source symbol, method)])
    "ES": ("MES", [("SPX", "basis"), ("SPY", "ratio")]),
    "NQ": ("MNQ", [("NDX", "basis"), ("QQQ", "ratio")]),
}
QUOTE_SYMBOL = {"SPX": "$SPX", "NDX": "$NDX"}
MAX_AGE_DAYS = 4          # an offset older than this (e.g. after a contract roll) is not trusted
_lock = threading.Lock()


def quote_price(q: dict):
    """Last price from a Schwab quote entry (futures and equities)."""
    qq = (q or {}).get("quote") or {}
    for k in ("lastPrice", "mark", "closePrice"):
        v = qq.get(k)
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if v > 0:
            return v
    return None


def find_quote(quotes: dict, root: str):
    """Schwab may key a futures quote as '/ES' or '/ESZ26'."""
    if root in quotes:
        return quotes[root]
    for k, v in quotes.items():
        if k.upper().startswith(root.upper()):
            return v
    return None


class OffsetBook:
    """Saved basis / ratio per (future, source), measured in regular hours."""

    def __init__(self, path: Path):
        self.path = path

    def _load(self):
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def get(self, fut, src):
        return self._load().get(f"{fut}|{src}")

    def put(self, fut, src, value, t=None):
        with _lock:
            d = self._load()
            d[f"{fut}|{src}"] = {"value": value, "t": int(t or time.time())}
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(d))
            tmp.replace(self.path)


def offset_for(book: OffsetBook, fut: str, src: str, method: str, fut_px, src_px, rth: bool, now=None):
    """Return (value, info). value: points (basis) or a multiplier (ratio)."""
    now = now or time.time()
    live = None
    if fut_px and src_px:
        live = fut_px - src_px if method == "basis" else fut_px / src_px
    if rth and live is not None:
        book.put(fut, src, live, now)
        return live, {"live": True, "t": int(now)}
    saved = book.get(fut, src)
    if saved and now - saved["t"] <= MAX_AGE_DAYS * 86400:
        return saved["value"], {"live": False, "t": saved["t"]}
    if live is not None:   # nothing saved yet: better than nothing, but flagged
        return live, {"live": True, "t": int(now), "approx": True}
    return None, {"error": "no price"}


def convert(price, method, value):
    if price is None or value is None:
        return None
    return round(price + value, 2) if method == "basis" else round(price * value, 2)


def tick_round(x, tick=0.25):
    return None if x is None else round(round(x / tick) * tick, 2)


def map_levels(g: dict, method: str, value: float) -> list[dict]:
    """The GEX result's key levels converted into futures prices (rounded to the 0.25 tick)."""
    out = []

    def add(kind, label, px, val=None):
        f = tick_round(convert(px, method, value))
        if f is not None:
            out.append({"kind": kind, "label": label, "source": px, "price": f, "value": val})

    cw, pw = g.get("callWall"), g.get("putWall")
    if cw and pw and cw["strike"] == pw["strike"]:
        add("wall", "Call+Put Wall", cw["strike"], cw["value"])
    else:
        if cw:
            add("call", "Call Wall", cw["strike"], cw["value"])
        if pw:
            add("put", "Put Wall", pw["strike"], pw["value"])
    if g.get("flip"):
        add("flip", "GEX Flip", g["flip"])
    walls = {x["source"] for x in out if x["kind"] in ("wall", "call", "put")}
    for lv in g.get("levels", []):
        if lv["strike"] in walls:
            continue
        add("pos" if lv["net"] >= 0 else "neg", f"GEX {'+' if lv['net'] >= 0 else '-'}${abs(lv['net']):.0f}M", lv["strike"], lv["net"])
    em = (g.get("emBands") or {}).get("daily")
    if em:
        add("em", "EM day high", em["upper"])
        add("em", "EM day low", em["lower"])
    ce = g.get("closeEst") or {}
    if ce.get("pin"):
        add("pin", "Pin (close est.)", ce["pin"])
    out.sort(key=lambda x: -x["price"])
    return out


TOS_COLOR = {"wall": "Color.CYAN", "call": "Color.CYAN", "put": "CreateColor(170, 90, 255)", "flip": "Color.YELLOW",
             "pos": "Color.CYAN", "neg": "CreateColor(170, 90, 255)", "em": "Color.LIGHT_GRAY", "pin": "Color.PINK"}
PINE_COLOR = {"wall": "color.aqua", "call": "color.aqua", "put": "color.rgb(170, 90, 255)", "flip": "color.yellow",
              "pos": "color.aqua", "neg": "color.rgb(170, 90, 255)", "em": "color.silver", "pin": "color.fuchsia"}


def thinkscript(fut: str, src: str, levels: list[dict], stamp: str) -> str:
    L = [f"# GEX levels from {src} options in /{fut} prices - generated {stamp}",
         "# Add this study to your /" + fut + " (or /M" + fut + ") chart only. Fixed numbers: paste a fresh copy each morning.",
         "declare upper;", "input showBubbles = yes;", "def lastBar = !IsNaN(close) and IsNaN(close[-1]);", ""]
    for i, x in enumerate(levels, 1):
        n = f"L{i}"
        L.append(f"plot {n} = {x['price']:.2f};")
        L.append(f"{n}.SetDefaultColor({TOS_COLOR.get(x['kind'], 'Color.GRAY')});")
        L.append(f"{n}.SetLineWeight({3 if x['kind'] in ('wall', 'call', 'put') else 2 if x['kind'] in ('flip', 'pos', 'neg') else 1});")
        if x["kind"] in ("flip", "em", "pin"):
            L.append(f"{n}.SetStyle(Curve.{'LONG_DASH' if x['kind'] == 'flip' else 'SHORT_DASH'});")
        L.append(f"{n}.HideBubble();")
        L.append(f'AddChartBubble(showBubbles and lastBar, {x["price"]:.2f}, "{x["label"]} ({src} {x["source"]:g})", '
                 f"{TOS_COLOR.get(x['kind'], 'Color.GRAY')}, yes);")
        L.append("")
    return "\n".join(L) + "\n"


def pine(fut: str, src: str, levels: list[dict], stamp: str) -> str:
    L = ["//@version=6",
         f'indicator("GEX {src} levels on {fut} {stamp[:10]}", overlay = true, max_lines_count = 60, max_labels_count = 60)',
         f"// Generated {stamp} by the GEX Levels dashboard. Fixed numbers: paste a fresh copy each morning.",
         f'onlyOn = input.bool(true, "Only show on {fut} / M{fut}")',
         'showLabels = input.bool(true, "Show labels")',
         f'ok = not onlyOn or syminfo.root == "{fut}" or syminfo.root == "M{fut}"',
         "",
         "drawLevel(float price, color col, int width, string style, string txt) =>",
         "    line.new(math.max(0, bar_index - 300), price, bar_index + 5, price, extend = extend.right, color = col, width = width, style = style)",
         "    if showLabels",
         "        label.new(bar_index + 5, price, txt, style = label.style_label_left, color = color.new(col, 15),",
         "                  textcolor = color.black, size = size.small)",
         "",
         "if barstate.islast and ok",
         "    for l in line.all",
         "        line.delete(l)",
         "    for b in label.all",
         "        label.delete(b)"]
    for x in levels:
        col = PINE_COLOR.get(x["kind"], "color.gray")
        w = 3 if x["kind"] in ("wall", "call", "put") else 2 if x["kind"] in ("flip", "pos", "neg") else 1
        st = "line.style_dashed" if x["kind"] in ("flip", "em", "pin") else "line.style_solid"
        L.append(f'    drawLevel({x["price"]:.2f}, {col}, {w}, {st}, "{x["label"]} ({src} {x["source"]:g})")')
    return "\n".join(L) + "\n"
