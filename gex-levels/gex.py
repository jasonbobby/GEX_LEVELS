"""GEX engine: turns a Schwab option-chain response into dealer gamma levels.

Convention (same as SpotGamma/Bullflow style GEX): dealers are long the calls
customers sell them and short the puts customers buy, so call gamma counts +
and put gamma counts -. Values are dollar gamma per 1% move, in $ millions.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np

SQRT2PI = math.sqrt(2 * math.pi)
MIN_T = 15 * 60 / (365 * 86400)  # floor: 15 minutes


def _bs_gamma(s, k, iv, t):
    """Black-Scholes gamma, vectorised. s may be scalar or array."""
    st = iv * np.sqrt(t)
    d1 = (np.log(s / k) + 0.5 * iv * iv * t) / st
    return np.exp(-0.5 * d1 * d1) / (SQRT2PI * s * st)


def _years_to_expiry(contract, now):
    exp = contract.get("expirationDate")
    if exp:
        try:
            dt = datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return max((dt - now).total_seconds() / (365 * 86400), MIN_T)
        except ValueError:
            pass
    dte = float(contract.get("daysToExpiration") or 0)
    return max(dte / 365, MIN_T)


def _num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


def _mid(c):
    """Option price: mark, else bid/ask midpoint, else last."""
    for v in (c.get("mark"),):
        v = _num(v)
        if v > 0:
            return v
    b, a = _num(c.get("bid")), _num(c.get("ask"))
    if b > 0 and a > 0:
        return (b + a) / 2
    v = _num(c.get("last"))
    return v if v > 0 else float("nan")


def expected_moves(rows, spot, today):
    """ATM straddle for the nearest expiration (daily) and the last expiration
    of this week (weekly). Falls back to 0.8 * S * IV * sqrt(T) without prices."""
    from datetime import date, timedelta
    exps = sorted({r["exp"] for r in rows})
    if not exps:
        return {}
    friday = today + timedelta(days=(4 - today.weekday()) % 7)
    weekly = max([e for e in exps if date.fromisoformat(e) <= friday] or [exps[0]])

    def em(exp):
        rs = [r for r in rows if r["exp"] == exp]
        k = min({r["strike"] for r in rs}, key=lambda x: abs(x - spot))
        c = next((r for r in rs if r["strike"] == k and r["side"] == "C"), None)
        p = next((r for r in rs if r["strike"] == k and r["side"] == "P"), None)
        if c and p and c["mid"] == c["mid"] and p["mid"] == p["mid"]:   # not NaN
            move, how = c["mid"] + p["mid"], "straddle"
        else:
            iv = next((r["iv"] for r in (c, p) if r and r["iv"] == r["iv"]), 0.25)
            t = (c or p)["t"]
            move, how = 0.8 * spot * iv * math.sqrt(t), "model"
        return {"exp": exp, "move": round(move, 2), "strike": k, "method": how}

    return {"daily": em(exps[0]), "weekly": em(weekly)}


def term_structure(rows, spot):
    """At-the-money IV and time to expiry for each expiration (calendar years)."""
    out = []
    for e in sorted({r["exp"] for r in rows}):
        rs = [r for r in rows if r["exp"] == e and r["iv"] == r["iv"]]
        if not rs:
            continue
        near = [r for r in rs if abs(r["strike"] / spot - 1) < 0.015] or \
            sorted(rs, key=lambda r: abs(r["strike"] - spot))[:4]
        ivs = sorted(r["iv"] for r in near)
        out.append({"exp": e, "t": max(r["t"] for r in rs), "iv": ivs[len(ivs) // 2]})
    return out


def detect_events(term, spot, ratio=1.6, min_move_pct=1.0):
    """Find expirations whose IV implies an extra jump (earnings, CPI, FOMC...).

    Total implied variance V = iv^2 * t should grow smoothly with time. When the
    variance added between two expirations is much bigger than the usual pace,
    an event is priced in that window. The extra variance gives the implied
    event move (0.8 x one standard deviation, the straddle convention) and the
    'ex-event' IV each later expiration should fall to once the event passes."""
    if len(term) < 3:
        return []
    V = [x["iv"] ** 2 * x["t"] for x in term]
    fwd = [term[0]["iv"]]                       # forward vol of each window
    for i in range(1, len(term)):
        dt = term[i]["t"] - term[i - 1]["t"]
        fwd.append(math.sqrt(max(V[i] - V[i - 1], 0) / dt) if dt > 0 else term[i]["iv"])
    base = sorted(fwd)[len(fwd) // 2]           # typical (median) forward vol
    events = []
    for i, f in enumerate(fwd):
        if f < ratio * base:
            continue
        dt = term[i]["t"] - (term[i - 1]["t"] if i else 0)
        ev = (V[i] - (V[i - 1] if i else 0)) - base ** 2 * dt
        if ev <= 0:
            continue
        move_pct = 0.8 * math.sqrt(ev) * 100
        if move_pct < min_move_pct:
            continue
        ex_iv = {x["exp"]: round(math.sqrt(max(V[j] - ev, 1e-8) / x["t"]), 4)
                 for j, x in enumerate(term) if j >= i}
        events.append({
            "after": term[i - 1]["exp"] if i else None, "by": term[i]["exp"],
            "movePct": round(move_pct, 2), "move": round(move_pct / 100 * spot, 2),
            "windowVol": round(f, 4), "baseVol": round(base, 4), "exIV": ex_iv,
        })
    events.sort(key=lambda e: -e["movePct"])
    return events[:2]


def max_pain(k, c, q, mu, spot):
    """Strike where all options of one expiration are worth the least at expiry.
    k strikes, c is_call, q open interest, mu multiplier. Returns (strike, $M there, $M at spot)."""
    k, c, q, mu = (np.asarray(x, dtype=float) for x in (k, c, q, mu))
    c = c.astype(bool)
    cands = np.unique(k)

    def val(x):
        return float((q * mu * np.where(c, np.maximum(x - k, 0), np.maximum(k - x, 0))).sum()) / 1e6

    pay = np.array([val(x) for x in cands])
    i = int(np.argmin(pay))
    return float(cands[i]), round(float(pay[i]), 1), round(val(spot), 1)


def max_pain_from_chain(chain, exp, spot):
    """Max pain over every strike of one expiration (chain fetched without a strike limit)."""
    rows = [r for r in flatten_chain(chain, 3650) if r["exp"] == exp]
    if not rows:
        return None
    return max_pain([r["strike"] for r in rows], [r["side"] == "C" for r in rows],
                    [r["oi"] for r in rows], [r["mult"] for r in rows], spot)


def close_estimate(strike, is_call, oi, mult, exp_arr, dg_oi, rows, spot):
    """Where the nearest expiration may settle, two classic ways (open interest only, no volume):
    - max pain: the price where all of that expiration's options are worth the least in total
      (option buyers lose the most / option sellers keep the most)
    - pin: the strike with the most open interest (that expiration only) within the remaining
      expected move; hedging of that open interest tends to hold price near it into the close."""
    if not len(strike):
        return None
    e0 = sorted(set(exp_arr.tolist()))[0]
    m = exp_arr == e0
    k, c, q, mu = strike[m], is_call[m], oi[m], mult[m]
    if q.sum() <= 0:
        return None
    mp, mp_val, spot_val = max_pain(k, c, q, mu, spot)
    # remaining move for this expiration: ATM straddle (falls back to the model move)
    em = expected_moves([r for r in rows if r["exp"] == e0], spot, datetime.now().date()).get("daily") or {}
    move = float(em.get("move") or 0.005 * spot)
    move = max(move, 0.002 * spot)
    lo, hi = spot - move, spot + move
    # pin = strike with the most open contracts (calls + puts) in the remaining range. Open interest is
    # fixed for the day, so the pin doesn't chase price the way "biggest gamma right now" does
    # (0DTE gamma is always largest at whatever strike price is sitting on).
    ois, net = {}, {}
    for kk, qq, mm, g in zip(k, q, mu, dg_oi[m]):
        if lo <= kk <= hi:
            ois[float(kk)] = ois.get(float(kk), 0.0) + float(qq * mm / 100)
            net[float(kk)] = net.get(float(kk), 0.0) + float(g)
    pos = {kk: v for kk, v in ois.items() if v > 0}
    pin = max(pos, key=lambda x: (pos[x], -abs(x - spot))) if pos else None
    tot = sum(pos.values())
    return {"exp": e0, "maxPain": mp, "maxPainValue": mp_val, "spotValue": spot_val, "maxPainStrikes": "loaded",
            "pin": pin, "pinOI": int(pos[pin]) if pin else None, "pinGex": round(net[pin], 1) if pin else None,
            "pinShare": round(pos[pin] / tot, 2) if pin and tot else None,
            "move": round(move, 2), "range": [round(lo, 2), round(hi, 2)]}


def osi_symbol(root: str, exp: str, side: str, strike: float) -> str:
    """OCC option symbol, e.g. 'QQQ   261127C00640000' (Schwab's format)."""
    return f"{root.upper():<6}{exp[2:4]}{exp[5:7]}{exp[8:10]}{side}{int(round(strike * 1000)):08d}"


def flatten_chain(chain: dict, max_days: int, now: datetime | None = None):
    """Return a list of dicts, one per contract, within max_days."""
    now = now or datetime.now(timezone.utc)
    rows = []
    root = str(chain.get("symbol") or "").replace("$", "")
    for side, key in (("C", "callExpDateMap"), ("P", "putExpDateMap")):
        for exp_key, strikes in (chain.get(key) or {}).items():
            exp_date = exp_key.split(":")[0]
            for strike_key, contracts in strikes.items():
                for c in contracts:
                    if c.get("nonStandard"):          # adjusted contracts (after splits etc.)
                        continue
                    dte = float(c.get("daysToExpiration") or 0)
                    if dte > max_days:
                        continue
                    iv = c.get("volatility")
                    try:
                        iv = float(iv) / 100.0
                    except (TypeError, ValueError):
                        iv = float("nan")
                    if not (0.01 < iv < 5):
                        iv = float("nan")
                    k_ = float(c.get("strikePrice", strike_key))
                    rows.append({
                        "sym": c.get("symbol") or osi_symbol(root, exp_date, side, k_),
                        "side": side,
                        "exp": exp_date,
                        "strike": float(c.get("strikePrice", strike_key)),
                        "oi": float(c.get("openInterest") or 0),
                        "vol": float(c.get("totalVolume") or 0),
                        "iv": iv,
                        "t": _years_to_expiry(c, now),
                        "mult": float(c.get("multiplier") or 100),
                        "bgamma": _num(c.get("gamma")),
                        "mid": _mid(c),
                    })
    return rows


def compute(chain: dict, max_days: int = 30, range_pct: float = 0.06,
            hot_ratio: float = 2.0, hot_min_vol: float = 5000,
            top_n: int = 6, now: datetime | None = None,
            gamma_source: str = "schwab", vol_weight: float = 0.0,
            dealer: dict | None = None, flow_today: dict | None = None) -> dict:
    """dealer: None = standard assumption (dealers long calls, short puts). Otherwise the flow-adjusted
    estimate {osi: (customers long, customers short)} from dealer.py; flow_today {osi: {"buy","sell"}}
    signs today's volume when vol_weight > 0."""
    spot = float(chain.get("underlyingPrice")
                 or (chain.get("underlying") or {}).get("last") or 0)
    if spot <= 0:
        raise ValueError("Chain has no underlying price")
    rows = flatten_chain(chain, max_days, now)
    if not rows:   # e.g. "Next expiration" on a Friday evening / weekend / before a holiday: use the nearest one
        allr = flatten_chain(chain, 3650, now)
        if allr:
            first = min(r["exp"] for r in allr)
            rows = [r for r in allr if r["exp"] == first]
    if not rows:
        raise ValueError("No contracts in the selected expiration window")

    strike = np.array([r["strike"] for r in rows])
    vol = np.array([r["vol"] for r in rows])
    # "estimated today": count part of today's volume as new positions (open interest
    # itself only updates overnight). 0 = open interest only.
    oi_raw = np.array([r["oi"] for r in rows])
    oi = oi_raw + vol_weight * vol
    iv = np.array([r["iv"] for r in rows])
    t = np.array([r["t"] for r in rows])
    mult = np.array([r["mult"] for r in rows])
    is_call = np.array([r["side"] == "C" for r in rows])
    sign = np.where(is_call, 1.0, -1.0)
    # dealer position in contracts (signed): standard = +OI calls / -OI puts (+ unsigned est. today)
    if dealer is None:
        qty, sgn = oi, sign
        tracked = None
    else:
        from dealer import dealer_position
        pos = np.zeros(len(rows))
        tr_ = 0.0
        for i, r in enumerate(rows):
            L, S = dealer.get(r["sym"], (0.0, 0.0))
            pos[i] = dealer_position(L, S, r["oi"], r["side"] == "C")
            tr_ += min(L + S, r["oi"])
            if vol_weight:
                f = (flow_today or {}).get(r["sym"])
                if f is not None:   # today's flow, signed: customers buying = dealers short
                    pos[i] -= vol_weight * (f.get("buy", 0) - f.get("sell", 0))
                else:
                    pos[i] += vol_weight * r["vol"] * (1.0 if r["side"] == "C" else -1.0)
        qty, sgn = np.abs(pos), np.sign(pos)
        tracked = tr_

    exp_arr = np.array([r["exp"] for r in rows])
    bgamma = np.array([r["bgamma"] for r in rows])

    # ---- clean implied vol, per expiration ----
    # Schwab sometimes reports junk IV (e.g. 0.09% on deep ITM, or huge values on
    # illiquid strikes). Junk IV near the money makes gamma explode, so anything
    # far from that expiration's at-the-money IV is replaced by the ATM IV.
    valid = ~np.isnan(iv)
    if valid.any():
        near = valid & (np.abs(strike / spot - 1) < 0.02)
        fallback = float(np.median(iv[near])) if near.any() else float(np.median(iv[valid]))
    else:
        fallback = 0.25
    for e in np.unique(exp_arr):
        m = exp_arr == e
        atm = m & valid & (np.abs(strike / spot - 1) < 0.015)
        e_atm = float(np.median(iv[atm])) if atm.any() else fallback
        bad = m & (~valid | (iv < 0.4 * e_atm) | (iv > 3.0 * e_atm))
        iv[bad] = e_atm

    for r_, v_ in zip(rows, iv):
        r_["iv"] = float(v_)
    term = term_structure(rows, spot)
    events = detect_events(term, spot)

    def dollar_gamma(s):
        """$M of hedging per 1% move, per contract row, at price s."""
        return qty * mult * _bs_gamma(s, strike, iv, t) * s * s * 0.01 / 1e6

    dg_model = dollar_gamma(spot)
    if gamma_source == "schwab":
        # Schwab's own per-contract gamma (what thinkorswim shows); model if missing/junk
        okg = ~np.isnan(bgamma) & (bgamma > 0) & (bgamma < 1)
        dg_broker = qty * mult * np.where(okg, bgamma, 0) * spot * spot * 0.01 / 1e6
        dg = np.where(okg, dg_broker, dg_model) * sgn
    else:
        dg = dg_model * sgn

    # ---- per strike ----
    lo, hi = spot * (1 - range_pct), spot * (1 + range_pct)
    strikes = np.unique(strike[(strike >= lo) & (strike <= hi)])
    by_strike = []
    for k in strikes:
        m = strike == k
        c, p = m & is_call, m & ~is_call
        row = {
            "strike": float(k),
            "call": round(float(dg[c].sum()), 2),
            "put": round(float(dg[p].sum()), 2),
            "callOI": int(oi_raw[c].sum()), "putOI": int(oi_raw[p].sum()),
            "callVol": int(vol[c].sum()), "putVol": int(vol[p].sum()),
        }
        row["net"] = round(row["call"] + row["put"], 2)
        row["hotCall"] = row["callVol"] >= hot_min_vol and row["callVol"] > hot_ratio * max(row["callOI"], 1)
        row["hotPut"] = row["putVol"] >= hot_min_vol and row["putVol"] > hot_ratio * max(row["putOI"], 1)
        by_strike.append(row)

    net_total = float(dg.sum())
    close_est = close_estimate(strike, is_call, oi_raw, mult, exp_arr,
                               dg if dealer is not None else dg * np.where(oi > 0, oi_raw / np.where(oi > 0, oi, 1), 0),
                               rows, spot)

    # ---- heatmap: net GEX by strike x expiration ----
    exps_sorted = sorted(np.unique(exp_arr).tolist())
    heat = []
    for k in strikes[::-1]:
        m = strike == k
        heat.append({"strike": float(k),
                     "cells": [round(float(dg[m & (exp_arr == e)].sum()), 3) for e in exps_sorted]})

    # ---- gamma profile and flip ----
    grid = np.linspace(spot * (1 - range_pct), spot * (1 + range_pct), 241)
    profile = np.array([float((dollar_gamma(s) * sgn).sum()) for s in grid])
    flips = []
    for i in range(1, len(grid)):
        a, b = profile[i - 1], profile[i]
        if (a < 0) != (b < 0):
            flips.append(float(grid[i - 1] + (grid[i] - grid[i - 1]) * (-a) / (b - a)))
    flip = min(flips, key=lambda x: abs(x - spot)) if flips else None

    # ---- walls and top levels ----
    call_wall = max(by_strike, key=lambda r: r["call"]) if by_strike else None
    put_wall = min(by_strike, key=lambda r: r["put"]) if by_strike else None
    top = sorted(by_strike, key=lambda r: abs(r["net"]), reverse=True)[:top_n]

    exps = sorted({r["exp"] for r in rows})
    if flip is None:
        regime_note = "flip outside range"
    else:
        regime_note = "above flip" if spot >= flip else "below flip"

    return {
        "spot": round(spot, 2),
        "netGEX": round(net_total, 1),
        "regime": "positive" if net_total >= 0 else "negative",
        "regimeNote": regime_note,
        "flip": round(flip, 2) if flip else None,
        "callWall": {"strike": call_wall["strike"], "value": call_wall["call"]} if call_wall else None,
        "putWall": {"strike": put_wall["strike"], "value": put_wall["put"]} if put_wall else None,
        "levels": [{"strike": r["strike"], "net": r["net"]} for r in top],
        "byStrike": by_strike,
        "profile": [{"price": round(float(g), 2), "gex": round(float(v), 1)} for g, v in zip(grid, profile)],
        "expirations": exps,
        "atmIV": round(fallback * 100, 1),
        "closeEst": close_est,
        "gammaSource": gamma_source,
        "dealerModel": "flow" if dealer is not None else "standard",
        "trackedOI": (round(tracked / max(float(oi_raw.sum()), 1.0), 3) if dealer is not None else None),
        "volWeight": vol_weight,
        "term": [{"exp": x["exp"], "iv": round(x["iv"], 4), "t": round(x["t"], 6)} for x in term],
        "events": events,
        "em": expected_moves(rows, spot, (now or datetime.now(timezone.utc)).astimezone().date()),
        "prevClose": (lambda v: None if v != v else v)(_num((chain.get("underlying") or {}).get("close"))),
        "heatmap": {"expirations": exps_sorted, "rows": heat},
        "contracts": len(rows),
    }
