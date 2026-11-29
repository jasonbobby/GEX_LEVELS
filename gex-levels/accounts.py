"""Read-only account view: positions, P/L and greeks from the Schwab Accounts API.

Nothing here can place, change or cancel orders. Option greeks come from one
quotes call for all held contracts. Account numbers are masked to the last 4.
"""
from __future__ import annotations

from datetime import date


def _f(x, d=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def parse_osi(sym: str):
    """'QQQ   261127C00640000' -> ('QQQ', '2026-11-27', 'C', 640.0)."""
    sym = sym or ""
    if len(sym) < 21:
        return None
    root, rest = sym[:6].strip(), sym[6:]
    try:
        exp = f"20{rest[0:2]}-{rest[2:4]}-{rest[4:6]}"
        return root, exp, rest[6], int(rest[7:15]) / 1000
    except (ValueError, IndexError):
        return None


def tos_symbol(sym: str):
    p = parse_osi(sym)
    if not p:
        return sym
    root, exp, cp, k = p
    ks = f"{k:g}" if k != int(k) else str(int(k))
    return f".{root}{exp[2:4]}{exp[5:7]}{exp[8:10]}{cp}{ks}"


def snapshot(client) -> dict:
    from schwab.client import Client
    r = client.get_accounts(fields=[Client.Account.Fields.POSITIONS])
    r.raise_for_status()
    accounts = r.json()
    raw_positions, out_accounts = [], []
    for a in accounts:
        sa = a.get("securitiesAccount", {})
        num = str(sa.get("accountNumber", ""))
        bal = sa.get("currentBalances", {}) or {}
        ini = sa.get("initialBalances", {}) or {}
        pos = sa.get("positions", []) or []
        day = sum(_f(p.get("currentDayProfitLoss")) for p in pos)
        # whole-day change incl. trades already closed: net liquidation now vs the start of the day
        nl_now, nl_start = bal.get("liquidationValue"), ini.get("liquidationValue") or ini.get("accountValue")
        day_change = (_f(nl_now) - _f(nl_start)) if nl_now is not None and nl_start not in (None, 0) else None
        out_accounts.append({
            "account": "…" + num[-4:] if num else "?", "type": sa.get("type"),
            "netLiq": _f(bal.get("liquidationValue")), "cash": _f(bal.get("cashBalance")),
            "buyingPower": _f(bal.get("buyingPower") or bal.get("availableFunds")),
            "dayPL": day, "dayChange": day_change, "positions": len(pos),
        })
        for p in pos:
            p["_account"] = "…" + num[-4:] if num else "?"
            raw_positions.append(p)

    # one quotes call for greeks/marks of every option (and the underlyings)
    opt_syms = [p["instrument"]["symbol"] for p in raw_positions
                if (p.get("instrument") or {}).get("assetType") == "OPTION"]
    unds = {(p.get("instrument") or {}).get("underlyingSymbol") for p in raw_positions} - {None}
    quotes = {}
    syms = sorted(set(opt_syms) | unds)
    for i in range(0, len(syms), 100):
        try:
            q = client.get_quotes(syms[i:i + 100])
            q.raise_for_status()
            quotes.update(q.json())
        except Exception:  # noqa: BLE001 - greeks are optional
            pass

    rows = []
    for p in raw_positions:
        ins = p.get("instrument") or {}
        qty = _f(p.get("longQuantity")) - _f(p.get("shortQuantity"))
        if qty == 0:
            continue
        typ, sym = ins.get("assetType"), ins.get("symbol", "")
        if typ == "CASH_EQUIVALENT":   # money-market sweep: cash, not market risk
            continue
        row = {
            "account": p["_account"], "type": typ, "symbol": sym, "qty": qty,
            "avg": _f(p.get("averagePrice")), "value": _f(p.get("marketValue")),
            "dayPL": _f(p.get("currentDayProfitLoss")),
            "openPL": _f(p.get("longOpenProfitLoss")) + _f(p.get("shortOpenProfitLoss")),
        }
        if typ == "OPTION":
            osi = parse_osi(sym)
            und = ins.get("underlyingSymbol") or (osi[0] if osi else "")
            q = (quotes.get(sym) or {}).get("quote", {})
            mult = 100.0
            row.update({
                "greeks": bool(q.get("delta") is not None),
                "underlying": und, "tos": tos_symbol(sym),
                "exp": osi[1] if osi else None, "cp": osi[2] if osi else ins.get("putCall", "?")[0],
                "strike": osi[3] if osi else _f(ins.get("strikePrice")),
                "mark": _f(q.get("mark")) or (abs(row["value"]) / abs(qty) / mult if qty else 0),
                "delta": qty * mult * _f(q.get("delta")), "gamma": qty * mult * _f(q.get("gamma")),
                "theta": qty * mult * _f(q.get("theta")), "vega": qty * mult * _f(q.get("vega")),
                "iv": _f(q.get("volatility")),
            })
            if row["exp"]:
                row["dte"] = (date.fromisoformat(row["exp"]) - date.today()).days
            if row["cp"] == "C":
                row["breakeven"] = row["strike"] + row["avg"]
            elif row["cp"] == "P":
                row["breakeven"] = row["strike"] - row["avg"]
        else:
            und = sym
            q = (quotes.get(sym) or {}).get("quote", {})
            row.update({"underlying": und, "mark": _f(q.get("lastPrice") or q.get("mark")) or (row["value"] / qty if qty else 0),
                        "delta": qty, "gamma": 0.0, "theta": 0.0, "vega": 0.0})
        uq = (quotes.get(row["underlying"]) or {}).get("quote", {})
        row["undPrice"] = _f(uq.get("lastPrice") or uq.get("mark"))
        rows.append(row)

    # underlying prices: quotes first, then the share position's own mark; None if unknown
    px = {}
    for r in rows:
        if r.get("undPrice"):
            px.setdefault(r["underlying"], r["undPrice"])
    for r in rows:
        if r["type"] != "OPTION" and r.get("mark"):
            px.setdefault(r["underlying"], r["mark"])
    for r in rows:
        r["undPrice"] = r.get("undPrice") or px.get(r["underlying"])
    # totals per underlying
    totals = {}
    for r in rows:
        t = totals.setdefault(r["underlying"], {"underlying": r["underlying"], "delta": 0.0, "gamma": 0.0,
                                                "theta": 0.0, "vega": 0.0, "dayPL": 0.0, "openPL": 0.0,
                                                "undPrice": r.get("undPrice"), "greeks": True})
        for k in ("delta", "gamma", "theta", "vega", "dayPL", "openPL"):
            t[k] += r.get(k, 0.0)
        if r["type"] == "OPTION" and not r.get("greeks"):
            t["greeks"] = False
    for t in totals.values():
        t["dollarDelta"] = t["delta"] * t["undPrice"] if t["undPrice"] else None
    return {"accounts": out_accounts, "positions": rows, "totals": sorted(totals.values(), key=lambda x: -abs(x["dollarDelta"] or 0))}


def demo() -> dict:
    """Sample positions for --demo."""
    rows = [
        {"account": "…1234", "type": "OPTION", "symbol": "QQQ   261127C00640000", "tos": ".QQQ261127C640", "underlying": "QQQ",
         "qty": 2, "avg": 3.85, "mark": 4.31, "value": 862, "dayPL": 140, "openPL": 92, "exp": "2026-11-27", "cp": "C",
         "strike": 640, "dte": 1, "delta": 82.4, "gamma": 5.3, "theta": -274, "vega": 37.4, "iv": 30.5, "breakeven": 643.85, "undPrice": 636.57},
        {"account": "…1234", "type": "OPTION", "symbol": "QQQ   261204P00625000", "tos": ".QQQ261204P625", "underlying": "QQQ",
         "qty": -1, "avg": 4.10, "mark": 3.20, "value": -320, "dayPL": 55, "openPL": 90, "exp": "2026-12-04", "cp": "P",
         "strike": 625, "dte": 8, "delta": 24.0, "gamma": -1.6, "theta": 31, "vega": -32.0, "iv": 33.0, "breakeven": 620.90, "undPrice": 636.57},
        {"account": "…1234", "type": "EQUITY", "symbol": "MRVL", "underlying": "MRVL", "qty": 100, "avg": 121.5, "mark": 133.64,
         "value": 13364, "dayPL": 210, "openPL": 1214, "delta": 100, "gamma": 0, "theta": 0, "vega": 0, "undPrice": 133.64},
    ]
    totals = {}
    for r in rows:
        t = totals.setdefault(r["underlying"], {"underlying": r["underlying"], "delta": 0, "gamma": 0, "theta": 0, "vega": 0,
                                                "dayPL": 0, "openPL": 0, "undPrice": r["undPrice"]})
        for k in ("delta", "gamma", "theta", "vega", "dayPL", "openPL"):
            t[k] += r[k]
    for t in totals.values():
        t["dollarDelta"] = t["delta"] * t["undPrice"]
    return {"accounts": [{"account": "…1234", "type": "MARGIN", "netLiq": 48210.55, "cash": 12004.1, "buyingPower": 24008.2,
                          "dayPL": 405, "dayChange": -310.0, "positions": 3}],
            "positions": rows, "totals": list(totals.values()), "demo": True}
