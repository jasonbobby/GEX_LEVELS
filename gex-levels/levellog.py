"""Daily level log: did the morning's GEX levels hold or break?

Each day the first reading of the levels is saved (walls, flip, top GEX
levels, expected-move bands, PDH/PDL). This module replays that day's
5-minute bars against them:
  - touched: a bar traded through the level (within 0.03%)
  - test:    'support' if price came down to it, 'resistance' if it came up
  - result:  'broke' if a later 5-min bar CLOSED more than 0.10% beyond it,
             otherwise 'held'
  - bounce:  the biggest move away from the level (in the holding direction)
             within 30 minutes of the first touch, in %
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:
    ET = None

TOUCH = 0.0003
BREAK = 0.0010


def levels_snapshot(r: dict) -> list[dict]:
    out = []
    if r.get("callWall"):
        out.append({"name": "Call wall", "kind": "wall", "price": r["callWall"]["strike"]})
    if r.get("putWall"):
        out.append({"name": "Put wall", "kind": "wall", "price": r["putWall"]["strike"]})
    if r.get("flip"):
        out.append({"name": "GEX flip", "kind": "flip", "price": r["flip"]})
    seen = {x["price"] for x in out}
    for lv in (r.get("levels") or [])[:4]:
        if lv["strike"] not in seen:
            out.append({"name": f"GEX level {lv['net']:+.0f}M", "kind": "gex", "price": lv["strike"]})
    em = (r.get("emBands") or {}).get("daily")
    if em:
        out.append({"name": "EM day high", "kind": "em", "price": em["upper"]})
        out.append({"name": "EM day low", "kind": "em", "price": em["lower"]})
    if r.get("pdh"):
        out.append({"name": "PDH", "kind": "pd", "price": r["pdh"]})
    if r.get("pdl"):
        out.append({"name": "PDL", "kind": "pd", "price": r["pdl"]})
    return out


def context(r: dict) -> dict:
    """Everything the game plan needs to rebuild the morning's zones later (edge tracker replay)."""
    def wall(w):
        return {"strike": w["strike"], "value": w.get("value")} if w else None
    em = r.get("emBands") or {}
    ce = r.get("closeEst") or {}
    return {
        "spot": r.get("spot"), "flip": r.get("flip"), "netGEX": r.get("netGEX"),
        "levels": [{"strike": x["strike"], "net": x["net"]} for x in (r.get("levels") or [])[:10]],
        "byStrike": [{"strike": b["strike"], "net": round(b["net"], 3)} for b in (r.get("byStrike") or [])
                     if r.get("spot") and abs(b["strike"] / r["spot"] - 1) < 0.07],
        "callWall": wall(r.get("callWall")), "putWall": wall(r.get("putWall")),
        "pdh": r.get("pdh"), "pdl": r.get("pdl"),
        "emBands": {k: em[k] for k in ("daily", "weekly") if em.get(k)},
        "closeEst": {k: ce.get(k) for k in ("exp", "pin", "maxPain")} if ce else None,
        "atmIV": r.get("atmIV"), "term": (r.get("term") or [])[:4],
    }


def evaluate(levels: list[dict], bars: list[dict]) -> list[dict]:
    """bars: [{time (epoch s), open, high, low, close}] for ONE session, in order."""
    out = []
    if not bars:
        return [{**lv, "touched": False, "result": "no data"} for lv in levels]
    for lv in levels:
        L = lv["price"]
        tol = L * TOUCH
        hit = next((i for i, b in enumerate(bars) if b["low"] - tol <= L <= b["high"] + tol), None)
        if hit is None:
            side = "above" if bars[-1]["close"] > L else "below"
            out.append({**lv, "touched": False, "result": "untouched", "priceWas": side})
            continue
        before = bars[hit - 1]["close"] if hit > 0 else bars[0]["open"]
        test = "support" if before >= L else "resistance"
        brk = L * BREAK
        broke_at = None
        for b in bars[hit:]:
            if (test == "support" and b["close"] < L - brk) or (test == "resistance" and b["close"] > L + brk):
                broke_at = b["time"]
                break
        # reaction after the touch: the touch bar's close, then the next 30 minutes
        after = [b for b in bars[hit + 1:] if b["time"] <= bars[hit]["time"] + 30 * 60]
        if test == "support":
            bounce = (max([bars[hit]["close"]] + [b["high"] for b in after]) - L) / L * 100
        else:
            bounce = (L - min([bars[hit]["close"]] + [b["low"] for b in after])) / L * 100
        out.append({**lv, "touched": True, "test": test, "touchTime": bars[hit]["time"],
                    "result": "broke" if broke_at else "held", "brokeTime": broke_at,
                    "bounce": round(max(bounce, 0), 2)})
    return out


def stats(days: list[dict]) -> list[dict]:
    """Hold/break rates per level kind over completed days."""
    agg = {}
    for d in days:
        if d.get("inProgress") or not d.get("bars"):   # unfinished days and days without data don't count
            continue
        for r in d["results"]:
            a = agg.setdefault(r["kind"], {"kind": r["kind"], "levels": 0, "touched": 0, "held": 0, "broke": 0, "bounce": []})
            a["levels"] += 1
            if r.get("touched"):
                a["touched"] += 1
                a[r["result"]] += 1
                a["bounce"].append(r.get("bounce", 0))
    out = []
    for a in agg.values():
        b = sorted(a.pop("bounce"))
        a["medianBounce"] = b[len(b) // 2] if b else None
        a["touchRate"] = a["touched"] / a["levels"] if a["levels"] else None
        a["holdRate"] = a["held"] / a["touched"] if a["touched"] else None
        out.append(a)
    order = {"wall": 0, "flip": 1, "gex": 2, "em": 3, "pd": 4}
    return sorted(out, key=lambda x: order.get(x["kind"], 9))


class LevelLog:
    def __init__(self, folder: Path):
        self.dir = folder
        self.dir.mkdir(exist_ok=True)

    def _snap_path(self, symbol, days):
        return self.dir / f"levels_{symbol}_{days}d.jsonl"

    def _res_path(self, symbol, days):
        return self.dir / f"levellog_{symbol}_{days}d.json"

    def snapshot_once(self, symbol, days, r):
        """Save the first levels of the day (later calls the same day do nothing)."""
        today = (datetime.now(ET) if ET else datetime.now()).date().isoformat()
        p = self._snap_path(symbol, days)
        if p.exists():
            last = p.read_text().strip().splitlines()[-1:]
            if last and json.loads(last[0]).get("date") == today:
                return
        rec = {"date": today, "t": int(datetime.now(timezone.utc).timestamp()), "levels": levels_snapshot(r), "ctx": context(r)}
        with p.open("a") as f:
            f.write(json.dumps(rec) + "\n")

    def snapshots(self, symbol, days):
        p = self._snap_path(symbol, days)
        if not p.exists():
            return []
        out = []
        for ln in p.read_text().splitlines():
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out

    def report(self, symbol, days, bars_for_day, max_days=20, session_over=False, started=True):
        """bars_for_day(date_iso) -> list of 5m bars (raises/returns [] if unavailable)."""
        try:
            done = json.loads(self._res_path(symbol, days).read_text())
        except (OSError, ValueError):
            done = {}
        today = (datetime.now(ET) if ET else datetime.now()).date().isoformat()
        out = []
        for snap in self.snapshots(symbol, days)[-max_days:]:
            d = snap["date"]
            if d in done:
                out.append(done[d])
                continue
            try:
                bars = bars_for_day(d)
            except Exception:  # noqa: BLE001
                bars = []
            live = d == today and not session_over
            day = {"date": d, "results": evaluate(snap["levels"], bars), "inProgress": live,
                   "notStarted": live and not started, "bars": len(bars)}
            if not live:
                done[d] = day          # finished sessions never change (or are past Schwab's 5-min history): cache them
            out.append(day)
        self._res_path(symbol, days).write_text(json.dumps(done))
        out.sort(key=lambda x: x["date"], reverse=True)
        return {"days": out, "stats": stats(out)}
