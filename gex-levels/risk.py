"""Daily risk guard: a maximum daily loss and a maximum number of trades per day.

Day P/L comes from Schwab: each account's net liquidation value now minus at the start of the day (so it
includes trades you already closed). Deposits or withdrawals made today also move that number. Trades today
are counted from the journal (each new opening order = one trade).

It warns on the dashboard; it never blocks or places orders.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

_lock = threading.Lock()
DEFAULTS = {"enabled": False, "maxLoss": 500.0, "maxTrades": 5, "warnPct": 80}


def _num(x, lo, hi, d):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return d
    return min(hi, max(lo, v)) if v == v else d


class RiskGuard:
    def __init__(self, path: Path):
        self.path = path

    def _read(self):
        try:
            d = json.loads(self.path.read_text())
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, d):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        tmp.replace(self.path)

    def settings(self) -> dict:
        d = self._read()
        return {k: d.get(k, v) for k, v in DEFAULTS.items()}

    def hits(self) -> dict:
        return self._read().get("hits", {})

    def update(self, body: dict) -> dict:
        with _lock:
            d = self._read()
            if "enabled" in body:
                d["enabled"] = bool(body["enabled"])
            if "maxLoss" in body:
                d["maxLoss"] = round(_num(body["maxLoss"], 0, 1e7, DEFAULTS["maxLoss"]), 2)
            if "maxTrades" in body:
                d["maxTrades"] = int(_num(body["maxTrades"], 0, 1000, DEFAULTS["maxTrades"]))
            if "warnPct" in body:
                d["warnPct"] = int(_num(body["warnPct"], 10, 100, DEFAULTS["warnPct"]))
            self._write(d)
        return self.settings()

    def evaluate(self, day: str, day_pl: float | None, trades: int, now: float | None = None) -> dict:
        """Status for today. Remembers the first time the loss limit was hit (for the journal's rule check)."""
        s = self.settings()
        now = now or time.time()
        out = {**s, "day": day, "dayPL": None if day_pl is None else round(day_pl, 2), "trades": trades,
               "level": "off", "msgs": []}
        if not s["enabled"]:
            return out
        lvl = "ok"
        warn = s["warnPct"] / 100.0
        if s["maxLoss"] > 0 and day_pl is not None:
            used = max(0.0, -day_pl) / s["maxLoss"]
            out["lossUsed"] = round(used, 3)
            if used >= 1:
                lvl = "hit"
                out["msgs"].append(f"Daily loss limit reached: down ${-day_pl:,.0f} today (limit ${s['maxLoss']:,.0f}). Stop trading for today.")
            elif used >= warn:
                lvl = "warn"
                out["msgs"].append(f"{used:.0%} of today's loss limit used: down ${-day_pl:,.0f} (limit ${s['maxLoss']:,.0f}).")
        if s["maxTrades"] > 0:
            out["tradesUsed"] = round(trades / s["maxTrades"], 3)
            if trades >= s["maxTrades"]:
                if lvl != "hit":
                    lvl = "hit" if trades > s["maxTrades"] else max(lvl, "warn", key=["ok", "warn", "hit"].index)
                out["msgs"].append(f"{trades} trades today (limit {s['maxTrades']})."
                                   + (" Over the limit." if trades > s["maxTrades"] else " That was the last one."))
            elif trades >= warn * s["maxTrades"] and trades > 0:
                lvl = max(lvl, "warn", key=["ok", "warn", "hit"].index)
                out["msgs"].append(f"{trades} of {s['maxTrades']} trades used today.")
        out["level"] = lvl
        # remember when the loss limit was first hit today
        if day_pl is not None and s["maxLoss"] > 0 and -day_pl >= s["maxLoss"]:
            with _lock:
                d = self._read()
                h = d.setdefault("hits", {})
                if day not in h:
                    h[day] = int(now)
                    # keep ~60 days
                    for k in sorted(h)[:-60]:
                        h.pop(k, None)
                    self._write(d)
        out["hitAt"] = self.hits().get(day)
        return out
