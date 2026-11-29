"""Trade journal: your real fills from Schwab (read-only), paired into round trips, each with the market
conditions at entry (gamma regime, distance to the flip and walls, whether a dashboard setup fired, IV rich or
cheap) and simple rule checks. Stats show where you make and lose money.

Fills are kept in history/journal_fills.json (one entry per Schwab transaction, deduplicated), so the context
captured when a fill is first seen is never lost. Notes you type are kept in history/journal_notes.json.
"""
from __future__ import annotations

import json
import threading
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # noqa: BLE001
    ET = None

_lock = threading.Lock()


def _f(x, d=0.0):
    try:
        v = float(x)
        return v if v == v else d
    except (TypeError, ValueError):
        return d


def parse_time(s) -> float | None:
    """Schwab times look like '2026-11-30T15:02:11+0000' (or with +00:00 / Z)."""
    if not s:
        return None
    s = str(s).strip().replace("Z", "+00:00")
    if len(s) >= 5 and s[-5] in "+-" and s[-3] != ":":
        s = s[:-2] + ":" + s[-2:]
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def et_date(ts: float) -> str:
    dt = datetime.fromtimestamp(ts, ET) if ET else datetime.fromtimestamp(ts)
    return dt.date().isoformat()


def osi_parts(sym: str):
    """'QQQ   261127C00640000' -> ('QQQ', '2026-11-27', 'C', 640.0)."""
    s = (sym or "").strip()
    if len(s) < 16:
        return None
    try:
        tail = s[-15:]
        root = s[:-15].strip()
        exp = f"20{tail[0:2]}-{tail[2:4]}-{tail[4:6]}"
        return root, exp, tail[6], int(tail[7:]) / 1000.0
    except (ValueError, IndexError):
        return None


def norm_und(sym: str) -> str:
    s = (sym or "").replace("$", "").upper()
    return {"SPXW": "SPX", "NDXP": "NDX", "RUTW": "RUT"}.get(s, s)


def parse_transactions(txns: list, account_last4: str = "") -> list[dict]:
    """Schwab TRADE transactions -> fills. One transaction can hold several legs (spreads)."""
    out = []
    for tx in txns or []:
        if str(tx.get("type", "TRADE")).upper() != "TRADE":
            continue
        if str(tx.get("status", "VALID")).upper() not in ("VALID", "EXECUTED", ""):
            continue
        ts = parse_time(tx.get("time") or tx.get("tradeDate"))
        if ts is None:
            continue
        items = tx.get("transferItems") or []
        fees = sum(abs(_f(i.get("cost"))) for i in items if i.get("feeType")
                   or ((i.get("instrument") or {}).get("assetType") == "CURRENCY"))
        legs = [i for i in items if not i.get("feeType")
                and (i.get("instrument") or {}).get("assetType") not in (None, "CURRENCY", "CASH_EQUIVALENT")]
        for n, it in enumerate(legs):
            ins = it.get("instrument") or {}
            amount, cost, price = _f(it.get("amount")), _f(it.get("cost")), _f(it.get("price"))
            qty = abs(amount)
            if qty <= 0 or price <= 0:
                continue
            # buy = money out (cost < 0); fall back to the sign of amount
            buy = cost < 0 if cost else amount > 0
            typ = ins.get("assetType") or "EQUITY"
            sym = ins.get("symbol") or ""
            parts = osi_parts(sym) if typ == "OPTION" else None
            und = norm_und(ins.get("underlyingSymbol") or (parts[0] if parts else sym))
            mult = 100.0 if typ == "OPTION" else 1.0
            if typ == "OPTION" and qty and abs(cost) > 0:
                m = abs(cost) / (qty * price)
                if 5 <= m <= 1500:                # e.g. 100, or 10 for mini options
                    mult = round(m)
            out.append({
                "id": f"{tx.get('activityId') or tx.get('transactionId') or ts}#{n}",
                "orderId": str(tx.get("orderId") or ""),
                "time": ts, "date": et_date(ts), "account": account_last4,
                "symbol": sym, "underlying": und, "type": "OPTION" if typ == "OPTION" else "STOCK",
                "cp": parts[2] if parts else None, "exp": parts[1] if parts else None,
                "strike": parts[3] if parts else None,
                "qty": qty if buy else -qty, "price": price, "mult": mult,
                "fees": round(fees / max(len(legs), 1), 4),
                "effect": it.get("positionEffect"),
            })
    return out


def direction(cp, signed_qty):
    """bullish / bearish exposure of an opening fill."""
    if cp == "C":
        return "bullish" if signed_qty > 0 else "bearish"
    if cp == "P":
        return "bearish" if signed_qty > 0 else "bullish"
    return "bullish" if signed_qty > 0 else "bearish"


def tod_bucket(ts, close_hhmm=(16, 0)):
    dt = datetime.fromtimestamp(ts, ET) if ET else datetime.fromtimestamp(ts)
    m = dt.hour * 60 + dt.minute
    o, c = 9 * 60 + 30, close_hhmm[0] * 60 + close_hhmm[1]
    if m < o or m >= c:
        return "outside hours"
    if m < o + 30:
        return "first 30 min"
    if m >= c - 60:
        return "last hour"
    return "midday"


class Journal:
    def __init__(self, folder: Path):
        self.dir = folder
        self.dir.mkdir(exist_ok=True)
        self.fills_path = self.dir / "journal_fills.json"
        self.notes_path = self.dir / "journal_notes.json"
        self.state_path = self.dir / "journal_state.json"

    # ------------------------------------------------------------------ storage
    def _read(self, p, default):
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            return default

    def _write(self, p, d):
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        tmp.replace(p)

    def fills(self) -> dict:
        return self._read(self.fills_path, {})

    def state(self) -> dict:
        return self._read(self.state_path, {})

    def set_state(self, **kw):
        with _lock:
            s = self.state()
            s.update(kw)
            self._write(self.state_path, s)

    def add(self, fills: list[dict], context_fn=None) -> int:
        """Store new fills (context captured now, once). Returns how many were new."""
        with _lock:
            have = self.fills()
            new = [f for f in fills if f["id"] not in have]
        for f in new:
            try:
                f["ctx"] = context_fn(f) if context_fn else {}
            except Exception as e:  # noqa: BLE001 - a fill without context is still a fill
                f["ctx"] = {"error": str(e)[:120]}
        if new:
            with _lock:
                have = self.fills()
                for f in new:
                    have.setdefault(f["id"], f)
                self._write(self.fills_path, have)
        return len(new)

    def notes(self) -> dict:
        return self._read(self.notes_path, {})

    def set_note(self, trade_id: str, text: str):
        with _lock:
            n = self.notes()
            text = (text or "").strip()[:1000]
            if text:
                n[trade_id] = text
            else:
                n.pop(trade_id, None)
            self._write(self.notes_path, n)

    # ------------------------------------------------------------------ round trips
    def trades(self, risk: dict | None = None, close_for_day=None, marks: dict | None = None):
        """FIFO-pair fills per account + contract into trades. Returns (closed trades, open positions).

        risk: {"maxLoss", "maxTrades", "hits": {date: ts}} for the rule checks.
        close_for_day(date) -> (h, m) closing time, for 0DTE checks. marks: {symbol: price} for open P/L.
        """
        fills = sorted(self.fills().values(), key=lambda f: (f["time"], f["id"]))
        notes = self.notes()
        lots = defaultdict(deque)   # (account, symbol) -> deque of open lots
        closed = []
        for f in fills:
            key = (f.get("account", ""), f["symbol"])
            q = f["qty"]
            book = lots[key]
            while q and book and (book[0]["qty"] > 0) != (q > 0):
                lot = book[0]
                take = min(abs(q), abs(lot["qty"]))
                sgn = 1 if lot["qty"] > 0 else -1          # +1 long lot, -1 short lot
                fee_lot = lot["fee_per"] * take
                fee_exit = (f.get("fees", 0.0) / abs(f["qty"])) * take if f["qty"] else 0.0
                pl = sgn * (f["price"] - lot["price"]) * take * f["mult"] - fee_lot - fee_exit
                tr = lot["trade"]
                tr["exits"].append({"time": f["time"], "price": f["price"], "qty": take})
                tr["pl"] += pl
                tr["closedQty"] += take
                lot["qty"] -= sgn * take
                q += sgn * take
                if lot["qty"] == 0:
                    book.popleft()
            if q:
                day = f["date"]
                # a new trade starts with each opening fill (scale-ins of the same order join it)
                tr = None
                if book and book[-1]["trade"].get("orderId") and book[-1]["trade"]["orderId"] == f.get("orderId"):
                    tr = book[-1]["trade"]
                if tr is None:
                    tr = {"id": f["id"], "orderId": f.get("orderId"), "account": f.get("account", ""),
                          "symbol": f["symbol"], "underlying": f["underlying"], "type": f["type"], "cp": f.get("cp"),
                          "exp": f.get("exp"), "strike": f.get("strike"), "side": "long" if q > 0 else "short",
                          "dir": direction(f.get("cp"), q), "entryTime": f["time"], "date": day, "mult": f["mult"],
                          "qty": 0.0, "cost": 0.0, "pl": 0.0, "closedQty": 0.0, "exits": [], "ctx": f.get("ctx") or {},
                          "note": notes.get(f["id"], "")}
                    closed.append(tr)
                tr["cost"] += abs(q) * f["price"]
                tr["qty"] += abs(q)
                book.append({"qty": q, "price": f["price"], "fee_per": f.get("fees", 0.0) / abs(f["qty"]), "trade": tr})

        # finish trades
        done, still_open = [], []
        risk = risk or {}
        # number each trade within its day (by entry time), for the trade-limit check
        per_day = defaultdict(list)
        for tr in closed:
            per_day[tr["date"]].append(tr)
        for day, trs in per_day.items():
            trs.sort(key=lambda x: x["entryTime"])
            for i, tr in enumerate(trs, 1):
                tr["nthToday"] = i
        for tr in closed:
            tr["entry"] = round(tr["cost"] / tr["qty"], 4) if tr["qty"] else None
            if tr["exits"]:
                xq = sum(x["qty"] for x in tr["exits"])
                tr["exit"] = round(sum(x["price"] * x["qty"] for x in tr["exits"]) / xq, 4)
                tr["exitTime"] = max(x["time"] for x in tr["exits"])
                tr["minutes"] = round((tr["exitTime"] - tr["entryTime"]) / 60, 1)
            tr["pl"] = round(tr["pl"], 2)
            tr["tod"] = tod_bucket(tr["entryTime"], close_for_day(tr["date"]) if close_for_day else (16, 0))
            tr["flags"] = self.flags(tr, risk, close_for_day)
            tr.pop("cost", None)
            if tr["closedQty"] + 1e-9 >= tr["qty"]:
                tr["status"] = "closed"
                done.append(tr)
            else:
                tr["status"] = "partly closed" if tr["closedQty"] else "open"
                tr["openQty"] = round(tr["qty"] - tr["closedQty"], 4)
                mk = (marks or {}).get(tr["symbol"])
                if mk is not None and tr["entry"] is not None:
                    s = 1 if tr["side"] == "long" else -1
                    tr["openPL"] = round(s * (mk - tr["entry"]) * tr["openQty"] * tr["mult"], 2)
                still_open.append(tr)
        done.sort(key=lambda x: -x["entryTime"])
        still_open.sort(key=lambda x: -x["entryTime"])
        return done, still_open

    @staticmethod
    def flags(tr, risk, close_for_day=None) -> list[str]:
        out = []
        ctx = tr.get("ctx") or {}
        if not ctx.get("setup"):
            out.append("No dashboard setup")
        vs = ctx.get("vol")
        if tr["type"] == "OPTION":
            if tr["side"] == "long" and vs == "rich":
                out.append("Bought options while IV was rich")
            if tr["side"] == "short" and vs == "cheap":
                out.append("Sold options while IV was cheap")
        reg = ctx.get("regime")
        # trading the breakout side in positive gamma, or fading in negative gamma, is against the playbook
        st = (ctx.get("setup") or {}).get("kind", "")
        if reg == "positive" and st in ("Breakout", "Breakdown"):
            out.append("Breakout trade in positive gamma")
        if reg == "negative" and st in ("Bounce", "Rejection"):
            out.append("Fade trade in negative gamma")
        hits = (risk.get("hits") or {})
        hit = hits.get(tr["date"])
        if hit and tr["entryTime"] >= hit:
            out.append("Opened after the daily loss limit")
        mt = risk.get("maxTrades") or 0
        if mt and tr.get("nthToday", 0) > mt:
            out.append(f"Trade #{tr['nthToday']} of the day (limit {mt})")
        if tr["type"] == "OPTION" and tr.get("exp") == tr["date"]:
            hh, mm = close_for_day(tr["date"]) if close_for_day else (16, 0)
            dt = datetime.fromtimestamp(tr["entryTime"], ET) if ET else datetime.fromtimestamp(tr["entryTime"])
            if 0 <= (hh * 60 + mm) - (dt.hour * 60 + dt.minute) < 30:
                out.append("0DTE opened in the last 30 minutes")
        return out


def stats(trades: list[dict]) -> dict:
    """P/L, win rate and expectancy overall and broken down by conditions at entry."""
    def summarize(ts):
        n = len(ts)
        if not n:
            return None
        wins = [t["pl"] for t in ts if t["pl"] > 0]
        losses = [t["pl"] for t in ts if t["pl"] <= 0]
        return {"n": n, "pl": round(sum(t["pl"] for t in ts), 2), "winRate": round(len(wins) / n, 3),
                "avgWin": round(sum(wins) / len(wins), 2) if wins else None,
                "avgLoss": round(sum(losses) / len(losses), 2) if losses else None,
                "expectancy": round(sum(t["pl"] for t in ts) / n, 2),
                "best": round(max(t["pl"] for t in ts), 2), "worst": round(min(t["pl"] for t in ts), 2)}

    def group(keyfn):
        g = defaultdict(list)
        for t in trades:
            g[keyfn(t)].append(t)
        return [{"key": k, **summarize(v)} for k, v in sorted(g.items(), key=lambda kv: -len(kv[1]))]

    def regime(t):
        r = (t.get("ctx") or {}).get("regime")
        return {"positive": "Positive gamma", "negative": "Negative gamma"}.get(r, "Unknown (dashboard off)")

    def flip_side(t):
        c = t.get("ctx") or {}
        if c.get("aboveFlip") is None:
            return "Unknown"
        return "Above the flip" if c["aboveFlip"] else "Below the flip"

    def setup(t):
        s = (t.get("ctx") or {}).get("setup")
        return f"{s['kind']} setup" if s else "No setup"

    def vol(t):
        return {"rich": "IV rich", "cheap": "IV cheap", "fair": "IV fair"}.get((t.get("ctx") or {}).get("vol"), "IV unknown")

    flags = defaultdict(list)
    for t in trades:
        for fl in t.get("flags") or []:
            key = "Trade # over the daily limit" if fl.startswith("Trade #") else fl
            flags[key].append(t)
    clean = [t for t in trades if not [f for f in t.get("flags") or [] if f != "No dashboard setup"]]
    return {
        "all": summarize(trades),
        "byRegime": group(regime),
        "byFlip": group(flip_side),
        "bySetup": group(setup),
        "byTime": group(lambda t: t.get("tod") or "Unknown"),
        "byVol": group(vol),
        "byDirection": group(lambda t: f"{t['side'].title()} {'call' if t.get('cp') == 'C' else 'put' if t.get('cp') == 'P' else 'stock'}"),
        "byUnderlying": group(lambda t: t["underlying"]),
        "flags": [{"key": k, **summarize(v)} for k, v in sorted(flags.items(), key=lambda kv: -len(kv[1]))],
        "followedRules": summarize(clean),
    }
