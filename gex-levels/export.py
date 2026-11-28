"""Turn today's GEX levels into a lightweight thinkorswim study and a
TradingView (Pine v6) indicator. Levels are written as fixed numbers, so the
scripts are tiny and don't slow either platform down. Regenerate each day.
"""
from __future__ import annotations

from datetime import datetime

# thinkorswim / TradingView ticker for each dashboard symbol
TOS_SYMBOL = {"SPX": "SPX", "NDX": "NDX", "RUT": "RUT"}
TV_SYMBOL = {"SPX": "SPX", "NDX": "NDX", "RUT": "RUT"}


def collect(d: dict) -> list[dict]:
    """Ordered list of {name, price, kind, label} for the scripts."""
    out = []
    pw, cw = d.get("putWall"), d.get("callWall")
    walls = set()
    if pw and cw and pw["strike"] == cw["strike"]:
        out.append({"name": "CallPutWall", "price": cw["strike"], "kind": "wall",
                    "label": f"Call+Put Wall {cw['strike']:g}"})
        walls.add(cw["strike"])
    else:
        if cw:
            out.append({"name": "CallWall", "price": cw["strike"], "kind": "call", "label": f"Call Wall {cw['strike']:g}"})
            walls.add(cw["strike"])
        if pw:
            out.append({"name": "PutWall", "price": pw["strike"], "kind": "put", "label": f"Put Wall {pw['strike']:g}"})
            walls.add(pw["strike"])
    if d.get("flip"):
        out.append({"name": "GammaFlip", "price": d["flip"], "kind": "flip", "label": f"GEX Flip {d['flip']:.2f}"})
    n = 0
    for lv in d.get("levels", []):
        if lv["strike"] in walls:
            continue
        n += 1
        sign = "+" if lv["net"] >= 0 else "-"
        out.append({"name": f"Level{n}", "price": lv["strike"], "kind": "pos" if lv["net"] >= 0 else "neg",
                    "label": f"{lv['strike']:g} {sign}${abs(lv['net']):.0f}M"})
    em = d.get("emBands") or {}
    if em.get("daily"):
        e = em["daily"]
        out.append({"name": "EMDayHigh", "price": e["upper"], "kind": "em", "label": f"EM day +{e['move']}"})
        out.append({"name": "EMDayLow", "price": e["lower"], "kind": "em", "label": f"EM day -{e['move']}"})
    if em.get("weekly") and (not em.get("daily") or em["weekly"]["exp"] != em["daily"]["exp"]):
        e = em["weekly"]
        out.append({"name": "EMWeekHigh", "price": e["upper"], "kind": "emw", "label": f"EM week +{e['move']}"})
        out.append({"name": "EMWeekLow", "price": e["lower"], "kind": "emw", "label": f"EM week -{e['move']}"})
    if d.get("pdh"):
        out.append({"name": "PDH", "price": d["pdh"], "kind": "pdh", "label": f"PDH {d['pdh']}"})
    if d.get("pdl"):
        out.append({"name": "PDL", "price": d["pdl"], "kind": "pdl", "label": f"PDL {d['pdl']}"})
    return out


TOS_COLOR = {
    "wall": "Color.CYAN", "call": "Color.CYAN", "put": "CreateColor(170, 90, 255)",
    "flip": "Color.YELLOW", "pos": "Color.CYAN", "neg": "CreateColor(170, 90, 255)",
    "em": "Color.LIGHT_GRAY", "emw": "Color.GRAY", "pdh": "Color.GREEN", "pdl": "Color.RED",
}
TOS_STYLE = {"flip": "Curve.LONG_DASH", "em": "Curve.SHORT_DASH", "emw": "Curve.MEDIUM_DASH",
             "pdh": "Curve.POINTS", "pdl": "Curve.POINTS"}
TOS_WEIGHT = {"wall": 3, "call": 3, "put": 3, "flip": 2, "pos": 2, "neg": 2}


def thinkscript(d: dict, symbol: str, days: int) -> str:
    sym = TOS_SYMBOL.get(symbol, symbol)
    ident = "".join(ch for ch in sym if ch.isalnum()) or "Symbol"
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    lv = collect(d)
    L = [
        f"# GEX levels for {sym} - generated {stamp} (expirations: next {days} days)",
        "# From the GEX Levels dashboard. Fixed numbers: paste a fresh copy each morning.",
        "declare upper;",
        "",
        f'input onlyOn{ident} = yes;   # hide the lines on other symbols',
        "input showBubbles = yes;",
        f'def ok = !onlyOn{ident} or GetSymbol() == "{sym}";',
        "def lastBar = !IsNaN(close) and IsNaN(close[-1]);",
        "",
    ]
    for x in lv:
        n, kind = x["name"], x["kind"]
        L.append(f"plot {n} = if ok then {x['price']:.2f} else Double.NaN;")
        L.append(f"{n}.SetDefaultColor({TOS_COLOR[kind]});")
        L.append(f"{n}.SetLineWeight({TOS_WEIGHT.get(kind, 1)});")
        if kind in TOS_STYLE:
            L.append(f"{n}.SetStyle({TOS_STYLE[kind]});")
        L.append(f"{n}.HideBubble();")
        L.append(f'AddChartBubble(showBubbles and ok and lastBar, {x["price"]:.2f}, "{x["label"]}", {TOS_COLOR[kind]}, yes);')
        L.append("")
    regime = "NEGATIVE gamma: breaks can run" if d["netGEX"] < 0 else "POSITIVE gamma: levels tend to hold"
    L.append(f'AddLabel(ok, "GEX {stamp[:10]} | Net {d["netGEX"]:+.0f}M | {regime}", '
             f'{"CreateColor(170, 90, 255)" if d["netGEX"] < 0 else "Color.CYAN"});')
    return "\n".join(L) + "\n"


PINE_COLOR = {
    "wall": "color.aqua", "call": "color.aqua", "put": "color.rgb(170, 90, 255)",
    "flip": "color.yellow", "pos": "color.aqua", "neg": "color.rgb(170, 90, 255)",
    "em": "color.silver", "emw": "color.gray", "pdh": "color.green", "pdl": "color.red",
}
PINE_STYLE = {"flip": "line.style_dashed", "em": "line.style_dashed", "emw": "line.style_dashed",
              "pdh": "line.style_dotted", "pdl": "line.style_dotted"}


def pine(d: dict, symbol: str, days: int) -> str:
    sym = TV_SYMBOL.get(symbol, symbol)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    lv = collect(d)
    L = [
        "//@version=6",
        f'indicator("GEX Levels {sym} {stamp[:10]}", overlay = true, max_lines_count = 60, max_labels_count = 60)',
        f"// Generated {stamp} by the GEX Levels dashboard (expirations: next {days} days).",
        "// Fixed numbers: paste a fresh copy each morning.",
        f'onlyOn = input.bool(true, "Only show on {sym}")',
        'showLabels = input.bool(true, "Show labels")',
        'extendLeft = input.int(300, "Bars to the left", minval = 10)',
        f'ok = not onlyOn or syminfo.ticker == "{sym}"',
        "",
        "drawLevel(float price, color c, int w, string st, string txt) =>",
        "    line.new(math.max(0, bar_index - extendLeft), price, bar_index + 5, price, color = c, width = w, style = st, extend = extend.right)",
        "    if showLabels",
        "        label.new(bar_index + 5, price, txt, style = label.style_label_left, color = color.new(c, 15),",
        "                  textcolor = color.black, size = size.small)",
        "",
        "if barstate.islast and ok",
        "    for l in line.all",
        "        line.delete(l)",
        "    for b in label.all",
        "        label.delete(b)",
    ]
    for x in lv:
        k = x["kind"]
        w = 3 if k in ("wall", "call", "put") else 2 if k in ("flip", "pos", "neg") else 1
        L.append(f'    drawLevel({x["price"]:.2f}, {PINE_COLOR[k]}, {w}, {PINE_STYLE.get(k, "line.style_solid")}, "{x["label"]}")')
    regime = "NEGATIVE gamma" if d["netGEX"] < 0 else "POSITIVE gamma"
    L += [
        "",
        "var table info = table.new(position.top_right, 1, 1)",
        "if barstate.islast and ok",
        f'    table.cell(info, 0, 0, "GEX {stamp[:10]} | Net {d["netGEX"]:+.0f}M | {regime}", '
        f'text_color = color.white, bgcolor = {"color.rgb(110, 50, 170)" if d["netGEX"] < 0 else "color.rgb(10, 120, 140)"}, text_size = size.small)',
    ]
    return "\n".join(L) + "\n"
