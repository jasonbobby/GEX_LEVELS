"""Live GEX dashboard - local web server.

Pulls option chains + prices from the Schwab Trader API (same data as
thinkorswim), computes dealer gamma exposure, serves http://127.0.0.1:8050

Run:  python server.py          (live, needs config.json + Schwab login)
      python server.py --demo   (sample data from 2026-11-25, no login)
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

import asyncio

from flask import Flask, Response, jsonify, request, send_from_directory

import candles as cdl
import history as hist
import export as exp
import trade as trd
import accounts as acct
import flow as flw
import levellog as lvl
from concurrent.futures import ThreadPoolExecutor
import gex

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.json"
TOKEN_PATH = HERE / "schwab_token.json"
DEMO_PATH = HERE / "demo_chain.json"
HISTORY = hist.History(HERE / "history")
import dealer as dlr  # noqa: E402
HIST_DIR = HERE / "history"
DEALERS = dlr.DealerBook(HIST_DIR)
FLOW_PER_SIDE, FLOW_EXPS = 16, 3   # streamed contracts for the flow estimate (config can change these)
LEVELLOG = lvl.LevelLog(HERE / "history")
CACHE_SECONDS = 20
TRADE_DAYS = 45        # expirations offered in the Trade view
TRADE_MAX_EXPS = 10

# Schwab symbols for indexes start with $
SYMBOL_MAP = {"SPX": "$SPX", "NDX": "$NDX", "RUT": "$RUT", "VIX": "$VIX"}
# strikes to request each side of price: indexes have 5-25 pt strikes, so they need more
STRIKES = {"SPX": 200, "NDX": 200, "RUT": 160}


def strike_count_for(symbol, default=80):
    return STRIKES.get(symbol, default)

app = Flask(__name__, static_folder=str(HERE / "static"))
import logging
logging.getLogger("werkzeug").setLevel(logging.WARNING)   # don't print every request
_cache: dict = {}
_lock = threading.Lock()
client = None
DEMO = False


# ---------------------------------------------------------------- Schwab
def make_client():
    if CONFIG_PATH.exists():
        tt = json.loads(CONFIG_PATH.read_text()).get("tastytrade")
        if tt:
            from tasty_client import TastyClient
            print("Connecting to tastytrade...")
            return TastyClient(tt["client_secret"], tt["refresh_token"])
    try:
        from schwab.auth import easy_client
    except ImportError:
        sys.exit("schwab-py is not installed. Run:  pip install -r requirements.txt")
    if not CONFIG_PATH.exists():
        sys.exit("config.json not found. Copy config.example.json to config.json "
                 "and put your Schwab app key and secret in it (see README).")
    cfg = json.loads(CONFIG_PATH.read_text())
    print("Connecting to Schwab... (a browser window opens if you need to log in)")
    return easy_client(
        api_key=cfg["app_key"],
        app_secret=cfg["app_secret"],
        callback_url=cfg.get("callback_url", "https://127.0.0.1:8182"),
        token_path=str(TOKEN_PATH),
    )


_chain_cache: dict = {}


def session_over_today() -> bool:
    """True once today's regular session has ended (or there is no session today)."""
    if DEMO:
        return False
    close = todays_close()
    if close is False:
        return True
    now = datetime.now(timezone.utc)
    if close:
        return now >= close
    et = datetime.now(cdl.ET) if cdl.ET else datetime.now()
    return et.weekday() >= 5 or (et.hour, et.minute) >= (16, 0)


def em_bands(symbol: str, result: dict):
    """Expected-move bands. During the day: locked at the first reading, anchored at the previous close.
    After the close: the next session's move (nearest remaining expiration) from the latest price, not locked."""
    em = result.get("em") or {}
    if session_over_today():
        bands = HISTORY.lock_em(symbol, {"weekly": em["weekly"]} if em.get("weekly") else None,
                                result.get("prevClose") or result["spot"]) or {}
        today = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date().isoformat()
        locked = HISTORY.locked_daily(symbol)
        if locked and locked.get("day") == today:   # today's band, for "expected move used today"
            bands["today"] = locked["band"]
        if em.get("daily"):
            a, v = result["spot"], em["daily"]
            bands["daily"] = {**v, "anchor": a, "upper": round(a + v["move"], 2), "lower": round(a - v["move"], 2), "next": True}
        return bands
    return HISTORY.lock_em(symbol, em, result.get("prevClose") or result["spot"])


def session_started_today() -> bool:
    """True if today is a trading day and the regular session has opened."""
    if DEMO:
        return True
    if todays_close() is False:
        return False
    et = datetime.now(cdl.ET) if cdl.ET else datetime.now()
    return et.weekday() < 5 and et.hour * 60 + et.minute >= cdl.REG_OPEN


def drop_expired(data: dict) -> dict:
    """After today's close, today's options have expired: remove them so they don't count in GEX,
    the expected move, the close estimate or the trade view."""
    if not session_over_today():
        return data
    today = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date().isoformat()
    out = dict(data)
    for key in ("callExpDateMap", "putExpDateMap"):
        m = data.get(key) or {}
        out[key] = {k: v for k, v in m.items() if k.split(":")[0] > today}
    return out


def fetch_chain(symbol: str, max_days: int, strike_count: int) -> dict:
    key = (symbol, max_days, strike_count)
    hit = _chain_cache.get(key)
    if hit and time.time() - hit[0] < 15:
        return hit[1]
    data = drop_expired(_fetch_chain(symbol, max_days, strike_count))
    _chain_cache[key] = (time.time(), data)
    return data


def _fetch_chain(symbol: str, max_days: int, strike_count: int) -> dict:
    from schwab.client import Client
    today = datetime.now().date()
    r = client.get_option_chain(
        SYMBOL_MAP.get(symbol, symbol),
        contract_type=Client.Options.ContractType.ALL,
        strike_count=strike_count,
        include_underlying_quote=True,
        from_date=today,
        # at least a week, so the next expiration is always included (weekends, holidays, weekly-only names)
        to_date=today + timedelta(days=max(max_days, 8)),
    )
    r.raise_for_status()
    data = r.json()
    path = HERE / f"last_chain_{symbol}.json"
    try:  # keep a recent raw chain (at most once a minute) to inspect if numbers look off
        if not path.exists() or time.time() - path.stat().st_mtime > 60:
            path.write_text(json.dumps(data))
    except OSError:
        pass
    return data


# ---------------------------------------------------------------- live stream
class Streamer(threading.Thread):
    """Keeps a Schwab streaming connection open and records the last trade
    price for every subscribed symbol. Falls back gracefully if Schwab
    refuses the stream (e.g. app lacks the Accounts and Trading product)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.prices = {}            # schwab symbol -> (price, epoch seconds)
        self.wanted = set()
        self.opt_wanted = set()     # option contracts streamed for the flow estimate
        self.flow = flw.FlowBook()
        self.flow.folder = HIST_DIR
        self.flow.load(HIST_DIR)          # keep today's flow across restarts
        self.status = "starting"
        self.message = ""

    def want(self, sym):
        self.wanted.add(sym)

    def run(self):
        asyncio.run(self._main())

    async def _main(self):
        from schwab.streaming import StreamClient
        F = StreamClient.LevelOneEquityFields
        fields = [F.SYMBOL, F.LAST_PRICE, F.TRADE_TIME_MILLIS]
        O = StreamClient.LevelOneOptionFields
        ofields = [O.SYMBOL, O.BID_PRICE, O.ASK_PRICE, O.LAST_PRICE, O.LAST_SIZE, O.TOTAL_VOLUME, O.TRADE_TIME_MILLIS]
        while True:
            try:
                sc = StreamClient(client)
                await sc.login()
                self.status, self.message = "live", "Streaming from Schwab"
                print("Live stream connected.")

                def on_quote(msg):
                    for item in msg.get("content", []):
                        px = item.get("LAST_PRICE")
                        if item.get("key") and px:
                            t = item.get("TRADE_TIME_MILLIS")
                            self.prices[item["key"]] = (float(px), (t / 1000) if t else time.time())

                sc.add_level_one_equity_handler(on_quote)
                sc.add_level_one_option_handler(self.flow.on_message)
                sent, opt_sent = set(), frozenset()
                last_save = time.time()
                while True:
                    if time.time() - last_save > 60:   # flow totals feed the flow-adjusted dealer model
                        try:
                            self.flow.save(HIST_DIR)
                        except OSError:
                            pass
                        last_save = time.time()
                    new = set(self.wanted) - sent
                    if new:
                        if sent:
                            await sc.level_one_equity_add(sorted(new), fields=fields)
                        else:
                            await sc.level_one_equity_subs(sorted(new), fields=fields)
                        sent |= new
                    want_opts = frozenset(self.opt_wanted)
                    if want_opts and want_opts != opt_sent:   # SUBS replaces the previous option list
                        await sc.level_one_option_subs(sorted(want_opts), fields=ofields)
                        opt_sent = want_opts
                    try:
                        await asyncio.wait_for(sc.handle_message(), timeout=1.0)
                    except asyncio.TimeoutError:
                        pass
            except Exception as e:  # keep the dashboard running on the 15-30s refresh
                text = f"{type(e).__name__}: {e}"
                if any(x in text for x in ("401", "403", "Forbidden", "userPreference", "AssertionError")):
                    self.message = ("Schwab refused the live stream. Add the 'Accounts and Trading "
                                    "Production' product to your Schwab app to enable it.")
                else:
                    self.message = "Stream disconnected, retrying: " + text[:150]
                self.status = "off"
                print("Live stream:", self.message)
                await asyncio.sleep(60)


class DemoStreamer(threading.Thread):
    """Fake ticks for --demo so the live candle can be tested offline."""

    def __init__(self, start_price, start_time):
        super().__init__(daemon=True)
        self.prices, self.wanted, self.opt_wanted = {}, set(), set()
        self.status, self.message = "live", "Demo ticks"
        self.p, self.t0, self.wall0 = start_price, start_time, time.time()
        self.flow = flw.FlowBook(big_premium=40_000, big_qty=300)
        ch = trd.demo_prices(json.loads(DEMO_PATH.read_text()), datetime(2026, 11, 25, 19, 0, tzinfo=timezone.utc))
        self.contracts = []
        for key in ("callExpDateMap", "putExpDateMap"):
            for strikes in ch[key].values():
                for cs in strikes.values():
                    for c in cs:
                        if abs(c["strikePrice"] - start_price) <= 12:
                            self.contracts.append(c)
        self.vols = {c["symbol"]: 1000 for c in self.contracts}
        for c in self.contracts:
            self.flow.update(c["symbol"], {"BID_PRICE": c["bid"], "ASK_PRICE": c["ask"], "LAST_PRICE": c["mark"],
                                           "TOTAL_VOLUME": 1000})

    def want(self, sym):
        self.wanted.add(sym)

    def run(self):
        rnd = random.Random(11)
        while True:
            self.p += rnd.gauss(0, 0.04)
            for s in self.wanted:
                self.prices[s] = (round(self.p, 2), self.t0 + (time.time() - self.wall0) * 6)
            for _ in range(3):   # a few fake option prints per tick
                c = rnd.choice(self.contracts)
                q = int(abs(rnd.gauss(0, 120))) + 1
                if rnd.random() < 0.04:
                    q *= 8
                buy = rnd.random() < (0.58 if c["putCall"] == "CALL" else 0.45)
                px = c["ask"] if buy else c["bid"]
                self.vols[c["symbol"]] += q
                self.flow.update(c["symbol"], {"LAST_PRICE": px, "TOTAL_VOLUME": self.vols[c["symbol"]]})
            time.sleep(0.5)


streamer = None


@app.route("/api/stream")
def api_stream():
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    sym = SYMBOL_MAP.get(symbol, symbol)
    if streamer is None:
        return Response("retry: 3600000\ndata: " + json.dumps({"status": "off", "msg": "streaming disabled"}) + "\n\n",
                        mimetype="text/event-stream")
    streamer.want(sym)

    def gen():
        last, last_status, idle = None, None, 0
        while True:
            if streamer.status != last_status:
                last_status = streamer.status
                yield "data: " + json.dumps({"status": streamer.status, "msg": streamer.message}) + "\n\n"
            p = streamer.prices.get(sym)
            if p and p != last:
                last, idle = p, 0
                yield "data: " + json.dumps({"price": p[0], "t": p[1]}) + "\n\n"
            else:
                idle += 1
                if idle >= 100:
                    idle = 0
                    yield ": keepalive\n\n"
            time.sleep(0.1)

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


_dealer_checked: dict = {}


def flows_between(d0: str, d1: str):
    """Sum of saved flow per contract for trading days d0 <= day < d1."""
    from datetime import date as _date
    a, b = _date.fromisoformat(d0), _date.fromisoformat(d1)
    out, d = {}, a
    while d < b:
        f = flw.flow_for_day(HIST_DIR, d.isoformat())
        for sym, v in (f or {}).items():
            o = out.setdefault(sym, {"buy": 0.0, "sell": 0.0})
            o["buy"] += v["buy"]; o["sell"] += v["sell"]
        d += timedelta(days=1)
    return out or None


def dealer_inputs(symbol: str):
    """Roll the flow-adjusted dealer state forward (at most every 5 min) and return
    ({osi: (customers long, customers short)}, state, today's flow by contract)."""
    today = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date()
    if time.time() - _dealer_checked.get(symbol, 0) > 300:
        _dealer_checked[symbol] = time.time()
        try:
            chain = fetch_chain(symbol, TRADE_DAYS, strike_count_for(symbol, 80))
            ois = {}
            for key, cp in (("callExpDateMap", "C"), ("putExpDateMap", "P")):
                for exp_key, strikes in (chain.get(key) or {}).items():
                    for cs in strikes.values():
                        for c in cs:
                            if c.get("symbol") and not c.get("nonStandard"):
                                ois[c["symbol"]] = (float(c.get("openInterest") or 0), exp_key.split(":")[0], cp,
                                                    float(c.get("strikePrice") or 0))
            st0 = DEALERS.load(symbol)
            DEALERS.update(symbol, today, ois,
                           lambda day: flows_between(day, today.isoformat()) if day else None)
            _ = st0
        except Exception as e:  # noqa: BLE001 - the standard model still works
            print("Dealer model update skipped:", e)
    pos, st = DEALERS.positions(symbol)
    ft = streamer.flow.today_by_contract() if streamer is not None and hasattr(streamer, "flow") else {}
    return pos, st, ft


def set_flow_contracts(symbol: str, chain: dict, per_side: int | None = None, n_exps: int | None = None):
    """Stream the near-the-money contracts of the nearest expirations for the flow estimate."""
    if streamer is None or DEMO:
        return
    per_side, n_exps = per_side or FLOW_PER_SIDE, n_exps or FLOW_EXPS
    spot = chain.get("underlyingPrice") or (chain.get("underlying") or {}).get("last")
    if not spot:
        return
    wanted = set()
    for key in ("callExpDateMap", "putExpDateMap"):
        for exp_key in sorted(chain.get(key) or {})[:n_exps]:
            strikes = sorted(chain[key][exp_key].items(), key=lambda kv: abs(float(kv[0]) - spot))[:2 * per_side]
            for _, cs in strikes:
                for c in cs:
                    if c.get("symbol") and not c.get("nonStandard"):
                        wanted.add(c["symbol"])
    streamer.opt_wanted = wanted


# ---------------------------------------------------------------- API
def demo_dealer(chain):
    """Made-up flow history for --demo: some strikes where customers sold calls / bought puts heavily."""
    rnd = random.Random(11)
    out = {}
    for r in gex.flatten_chain(chain, 3650, datetime(2026, 11, 25, 20, 45, tzinfo=timezone.utc)):
        oi = r["oi"]
        if oi <= 0:
            continue
        tracked = oi * rnd.uniform(0.2, 0.7)
        long_share = rnd.uniform(0.3, 0.9) if r["side"] == "P" else rnd.uniform(0.15, 0.75)
        out[r["sym"]] = (tracked * long_share, tracked * (1 - long_share))
    return out


def demo_oichange():
    rnd = random.Random(5)
    rows = []
    for k in range(626, 648):
        for cp in ("C", "P"):
            d = rnd.randint(-900, 1600)
            b, s_ = rnd.randint(0, 2500), rnd.randint(0, 2500)
            net = max(-max(d, 0), min(max(d, 0), b - s_)) if d > 0 else 0
            rest = (d - abs(net)) / 2 if d > 0 else 0
            rows.append({"strike": float(k), "cp": cp, "dOI": d, "bought": b, "sold": s_,
                         "openL": max(net, 0) + rest, "openS": max(-net, 0) + rest, "closed": -d if d < 0 else 0, "flow": True})
    return {"from": "2026-11-24", "to": "2026-11-25", "flowDay": True, "days": 12, "rows": rows, "demo": True}


def demo_history(r):
    rnd = random.Random(3)
    t0 = int(datetime(2026, 11, 25, 14, 30, tzinfo=timezone.utc).timestamp())
    out, net = [], -350.0
    for i in range(0, 390, 1):
        net += rnd.gauss(-0.7, 6)
        out.append({"t": t0 + 60 * i, "spot": None, "net": round(net, 1), "flip": r["flip"],
                    "callWall": 650.0, "putWall": 635.0 if i < 200 else 640.0, "top": 640.0})
    out[-1]["net"] = r["netGEX"]
    return out


_candle_cache: dict = {}
CANDLE_TTL = {"1m": 15, "5m": 30, "15m": 60, "30m": 60, "1h": 120, "4h": 300, "D": 600, "W": 1800, "M": 3600}


_prev_cache: dict = {}
_hours_cache: dict = {}


def get_prev_day(symbol: str):
    hit = _prev_cache.get(symbol)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    try:
        prev = cdl.prev_day(client, SYMBOL_MAP.get(symbol, symbol))
    except Exception as e:  # noqa: BLE001
        print("Previous-day high/low unavailable:", e)
        prev = hit[1] if hit else {}
    _prev_cache[symbol] = (time.time(), prev)
    return prev


def half_day_closes():
    """{date: close minute ET} for early closes over the last ~2 months (rule-based) plus today's
    actual close from Schwab market hours."""
    today = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date()
    out = cdl.early_closes(today - timedelta(days=70), today)
    close = todays_close()
    if close:
        lt = close.astimezone(cdl.ET) if cdl.ET else close.astimezone()
        m = lt.hour * 60 + lt.minute
        if m < cdl.REG_CLOSE:
            out[lt.date()] = m
        else:
            out.pop(lt.date(), None)
    return out or None


_fullexp_cache = {}


def full_expiration_chain(symbol: str, exp: str):
    """Every strike of one expiration, for max pain. Open interest doesn't change during the day,
    so this is fetched at most every 30 minutes."""
    from schwab.client import Client
    from datetime import date
    key = (symbol, exp)
    hit = _fullexp_cache.get(key)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    d = date.fromisoformat(exp)
    r = client.get_option_chain(SYMBOL_MAP.get(symbol, symbol), contract_type=Client.Options.ContractType.ALL,
                                from_date=d, to_date=d)
    r.raise_for_status()
    data = r.json()
    _fullexp_cache[key] = (time.time(), data)
    return data


def apply_full_max_pain(symbol: str, result: dict):
    ce = result.get("closeEst")
    if not ce:
        return
    try:
        mp = gex.max_pain_from_chain(full_expiration_chain(symbol, ce["exp"]), ce["exp"], result["spot"])
    except Exception:  # noqa: BLE001 - keep the max pain from the strikes already loaded
        return
    if mp:
        ce["maxPain"], ce["maxPainValue"], ce["spotValue"] = mp
        ce["maxPainStrikes"] = "all"


def get_candles(symbol: str, tf: str, ext: bool = False):
    ext = bool(ext) and tf in cdl.INTRADAY
    key = (symbol, tf, ext)
    hit = _candle_cache.get(key)
    if hit and time.time() - hit[0] < CANDLE_TTL[tf]:
        return hit[1]
    closes = half_day_closes() if tf in cdl.INTRADAY else None
    bars, daily = cdl.fetch(client, SYMBOL_MAP.get(symbol, symbol), tf, ext, closes)
    _candle_cache[key] = (time.time(), (bars, daily))
    return bars, daily


_sess_cache: dict = {}


def session_on(d):
    """(open, close) of the regular session on date d from Schwab market hours, False if closed,
    None if unknown. Cached for 6 hours per date."""
    from schwab.client import Client
    hit = _sess_cache.get(d)
    if hit and (hit[1] is not None or time.time() - hit[0] < 300) and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    val = None
    try:
        r = client.get_market_hours([Client.MarketHours.Market.OPTION, Client.MarketHours.Market.EQUITY], date=d)
        r.raise_for_status()
        val = trd.regular_session(r.json())
    except Exception as e:  # noqa: BLE001
        print("Market hours unavailable for", d, e)
    _sess_cache[d] = (time.time(), val)
    return val


def next_session():
    """Next regular session after today's (skips weekends and holidays). None if unknown."""
    d = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date()
    for i in range(1, 8):
        nd = d + timedelta(days=i)
        if nd.weekday() >= 5:
            continue
        v = session_on(nd)
        if v is None:
            return None
        if v:
            return v
    return None


def todays_close():
    """Today's regular-session close from Schwab market hours (handles half days)."""
    from datetime import date
    today = date.today()
    hit = _hours_cache.get(today)
    if hit and (hit[1] is not None or time.time() - hit[0] < 300):   # retry a failed lookup after 5 min
        return hit[1]
    close = None
    try:
        from schwab.client import Client
        r = client.get_market_hours([Client.MarketHours.Market.OPTION, Client.MarketHours.Market.EQUITY], date=today)
        r.raise_for_status()
        close = trd.regular_close(r.json())
    except Exception as e:  # noqa: BLE001 - fall back to 4:00 pm ET
        print("Market hours unavailable, assuming 4:00 pm ET close:", e)
    _hours_cache[today] = (time.time(), close)
    return close


_vol_cache: dict = {}


def get_vol_context(symbol: str) -> dict:
    """Events and expected moves from ~45 days of expirations, whatever GEX window
    is selected (cached 5 minutes)."""
    hit = _vol_cache.get(symbol)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    chain = fetch_chain(symbol, TRADE_DAYS, strike_count_for(symbol))
    spot = float(chain.get("underlyingPrice") or (chain.get("underlying") or {}).get("last") or 0)
    rows = gex.flatten_chain(chain, TRADE_DAYS)
    ctx = {"events": gex.detect_events(gex.term_structure(rows, spot), spot) if spot else [],
           "em": gex.expected_moves(rows, spot, datetime.now().date()) if spot and rows else {}}
    _vol_cache[symbol] = (time.time(), ctx)
    return ctx


def get_events(symbol: str):
    return get_vol_context(symbol)["events"]


def apply_vol_context(symbol: str, result: dict):
    """Replace window-limited events / expected moves with the 45-day ones."""
    try:
        ctx = get_vol_context(symbol)
        result["events"] = ctx["events"]
        if ctx["em"]:
            result["em"] = ctx["em"]
    except Exception as e:  # noqa: BLE001 - keep the window-based values
        print("Event / expected-move context unavailable:", e)


def build(symbol: str, max_days: int, range_pct: float, strike_count: int,
          gsrc: str = "schwab", tf: str = "1m", volw: float = 0.0, ext: bool = False, dmodel: str = "standard") -> dict:
    if DEMO:
        chain = json.loads(DEMO_PATH.read_text())
        now = datetime(2026, 11, 25, 20, 45, tzinfo=timezone.utc)
        dpos = demo_dealer(chain) if dmodel == "flow" else None
        ft = streamer.flow.today_by_contract() if dmodel == "flow" and streamer is not None else None
        result = gex.compute(chain, max_days=max_days, range_pct=range_pct, now=now, gamma_source=gsrc, vol_weight=volw,
                             dealer=dpos, flow_today=ft)
        if dmodel == "flow":
            result["dealerInfo"] = {"days": 12, "day": "2026-11-25", "demo": True}
        bars, daily = cdl.demo(tf, result["spot"], ext) if tf else ([], False)
        prev = {"pdh": 634.89, "pdl": 607.74}
        result["symbol"] = "QQQ (DEMO 11/25)"
        a = 627.52  # demo previous close
        result["emBands"] = {k: {**v, "anchor": a, "upper": round(a + v["move"], 2), "lower": round(a - v["move"], 2)}
                             for k, v in (result.get("em") or {}).items()}
        result["history"] = demo_history(result)
    else:
        chain = fetch_chain(symbol, max_days, strike_count_for(symbol, strike_count))
        dpos = ft = None
        if dmodel == "flow":
            dpos, dst, ft = dealer_inputs(symbol)
        result = gex.compute(chain, max_days=max_days, range_pct=range_pct, gamma_source=gsrc, vol_weight=volw,
                             dealer=dpos, flow_today=ft)
        if dmodel == "flow":
            result["dealerInfo"] = {"days": dst.get("days", 0), "day": dst.get("day")}
        if tf:
            set_flow_contracts(symbol, chain)
        apply_vol_context(symbol, result)
        if tf:
            apply_full_max_pain(symbol, result)
        bars, daily = [], tf in ("D", "W", "M")
        if tf:   # tf=None: levels only (export / trade view don't need candles)
            try:
                bars, daily = get_candles(symbol, tf, ext)
                if daily and session_started_today():   # only on a trading day, once it has opened
                    bars = cdl.patch_today(bars, tf, chain.get("underlying"),
                                           (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date())
            except Exception as e:  # noqa: BLE001 - keep the GEX even if the price history fails
                result["candleError"] = f"Price history unavailable for {tf}: {type(e).__name__}: {e}"[:200]
        prev = get_prev_day(symbol)
        result["symbol"] = symbol
        result["emBands"] = em_bands(symbol, result)
        # history and the level log only track the standard (open-interest) GEX
        result["history"] = (HISTORY.record(symbol, max_days, result) if not volw and dmodel == "standard"
                             else HISTORY.today(symbol, max_days))
    result["candles"] = bars
    result["daily"] = daily
    # regular session in ET minutes, so live ticks can be coloured as pre/post market
    hd = None if DEMO else half_day_closes()
    _today = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date()
    result["session"] = {"open": cdl.REG_OPEN, "close": (hd or {}).get(_today, cdl.REG_CLOSE), "etBased": cdl.ET is not None}
    result["tf"] = tf
    result.update(prev)
    # the level log records the levels a session started with: only before/during a session, never after
    # the close or on a holiday (those levels belong to the next session)
    if not DEMO and not volw and dmodel == "standard" and not session_over_today():
        try:
            LEVELLOG.snapshot_once(symbol, max_days, result)
        except OSError:
            pass
    result["updated"] = datetime.now().strftime("%H:%M:%S")
    return result


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


_last_good = {}


def friendly_error(e: Exception) -> str:
    text = f"{type(e).__name__}: {e}"
    if any(x in text for x in ("getaddrinfo", "11001", "Name or service not known", "nodename nor servname",
                               "ConnectError", "ConnectTimeout", "ReadTimeout", "Connection reset", "RemoteProtocolError")):
        return ("Can't reach Schwab right now (internet, Wi-Fi/VPN or DNS problem on this PC). "
                "Retrying automatically. Details: " + text[:120])
    return text[:300]


@app.route("/api/gex")
def api_gex():
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    max_days = int(request.args.get("days", 30))
    range_pct = float(request.args.get("range", 6)) / 100
    strike_count = int(request.args.get("strikes", 80))
    gsrc = request.args.get("gamma", "schwab")
    tf = request.args.get("tf", "1m")
    if tf not in cdl.TIMEFRAMES:
        tf = "1m"
    volw = min(1.0, max(0.0, float(request.args.get("volw", 0) or 0)))
    ext = request.args.get("ext", "0") in ("1", "true", "yes")
    dmodel = "flow" if request.args.get("dealer") == "flow" else "standard"
    key = (symbol, max_days, range_pct, strike_count, gsrc, tf, volw, ext, dmodel)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return jsonify(hit[1])
    try:
        data = build(symbol, max_days, range_pct, strike_count, gsrc, tf, volw, ext, dmodel)
    except Exception as e:  # show the problem on the page instead of crashing
        msg = friendly_error(e)
        with _lock:
            good = _last_good.get(key)
        if good:   # keep showing the last good data, marked as stale
            return jsonify({**good, "stale": f"{msg} Showing data from {good['updated']}."})
        return jsonify({"error": msg}), 500
    with _lock:
        _cache[key] = (time.time(), data)
        _last_good[key] = data
    return jsonify(data)


# ---------------------------------------------------------------- export
def cached_build(symbol, max_days, tf=None, dmodel="standard"):
    key = (symbol, max_days, 0.06, 80, "schwab", tf, 0.0, False, dmodel)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
    data = build(symbol, max_days, 0.06, 80, "schwab", tf, dmodel=dmodel)
    with _lock:
        _cache[key] = (time.time(), data)
    return data


@app.route("/api/oichange")
def api_oichange():
    """Last overnight open-interest change vs the previous day's bought/sold flow, per strike."""
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    try:
        if DEMO:
            return jsonify(demo_oichange())
        dealer_inputs(symbol)
        spot = None
        for k_, (_, ch) in list(_chain_cache.items()):
            if k_[0] == symbol:
                spot = ch.get("underlyingPrice")
        return jsonify(DEALERS.oi_change(symbol, spot))
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500


@app.route("/api/export")
def api_export():
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    max_days = int(request.args.get("days", 7))
    dmodel = "flow" if request.args.get("dealer") == "flow" else "standard"
    try:
        d = cached_build(symbol, max_days, dmodel=dmodel)
    except Exception as e:
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500
    sym = symbol.split(" ")[0]
    tos, pine = exp.thinkscript(d, sym, max_days), exp.pine(d, sym, max_days)
    out = HERE / "exports"
    out.mkdir(exist_ok=True)
    (out / f"{sym}_levels_thinkscript.txt").write_text(tos)
    (out / f"{sym}_levels_pine.txt").write_text(pine)
    return jsonify({"thinkscript": tos, "pine": pine, "levels": exp.collect(d), "folder": str(out)})


# ---------------------------------------------------------------- trade view
@app.route("/api/trade")
def api_trade():
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    max_days = int(request.args.get("days", 7))
    dmodel = "flow" if request.args.get("dealer") == "flow" else "standard"
    try:
        g = cached_build(symbol, max_days, dmodel=dmodel)
        if DEMO:
            now = datetime(2026, 11, 25, 19, 0, tzinfo=timezone.utc)
            chain = trd.demo_prices(json.loads(DEMO_PATH.read_text()), now)
            t = trd.chain_table(chain, "QQQ", now=now)
            t["secsToClose"] = 2 * 3600
        else:
            # contracts to trade: always the next ~45 days, whatever window the GEX uses
            chain = fetch_chain(symbol, max(max_days, TRADE_DAYS), strike_count_for(symbol))
            root = {"SPX": "SPXW", "NDX": "NDXP"}.get(symbol, symbol)
            t = trd.chain_table(chain, root, max_exps=TRADE_MAX_EXPS, close_dt=todays_close(),
                                next_sess=next_session() if session_over_today() else None)
    except Exception as e:
        return jsonify({"error": f"{type(e).__name__}: {e}"}), 500
    keep = ("symbol", "spot", "netGEX", "regime", "flip", "callWall", "putWall", "levels",
            "byStrike", "emBands", "pdh", "pdl", "atmIV", "events", "term")
    t["gex"] = {k: g.get(k) for k in keep}
    if not DEMO:
        try:
            t["gex"]["events"] = get_events(symbol)
        except Exception:  # noqa: BLE001
            pass
    t["gex"]["heatmap"] = g.get("heatmap")
    t["updated"] = datetime.now().strftime("%H:%M:%S")
    return jsonify(t)


# ---------------------------------------------------------------- scanner
_scan_cache: dict = {}


def scan_one(symbol, max_days):
    key = (symbol, max_days)
    hit = _scan_cache.get(key)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    try:
        if DEMO:
            chain = json.loads(DEMO_PATH.read_text())
            r = gex.compute(chain, max_days=max_days, now=datetime(2026, 11, 25, 20, 45, tzinfo=timezone.utc))
            r["emBands"] = {k: {**v, "upper": 627.52 + v["move"], "lower": 627.52 - v["move"]}
                            for k, v in (r.get("em") or {}).items()}
        else:
            chain = fetch_chain(symbol, max_days, strike_count_for(symbol, 60))
            r = gex.compute(chain, max_days=max_days)
            apply_vol_context(symbol, r)
            r["emBands"] = em_bands(symbol, r)
        spot = r["spot"]
        pct = lambda x: None if x is None else round((x / spot - 1) * 100, 2)
        cw, pw = r.get("callWall"), r.get("putWall")
        em = (r.get("emBands") or {}).get("daily")
        hot = sum(1 for x in r["byStrike"] if x["hotCall"] or x["hotPut"])
        row = {
            "symbol": symbol, "spot": spot, "netGEX": r["netGEX"], "regime": r["regime"],
            "flip": r["flip"], "flipPct": pct(r["flip"]),
            "callWall": cw["strike"] if cw else None, "callWallPct": pct(cw["strike"]) if cw else None,
            "putWall": pw["strike"] if pw else None, "putWallPct": pct(pw["strike"]) if pw else None,
            "top": r["levels"][0] if r["levels"] else None,
            "emMove": em["move"] if em else None, "emPct": round(em["move"] / spot * 100, 2) if em else None,
            "emPos": round((spot - em["lower"]) / (em["upper"] - em["lower"]) * 100) if em and em["upper"] > em["lower"] else None,
            "atmIV": r["atmIV"], "hot": hot,
            "event": r["events"][0] if r.get("events") else None,
        }
    except Exception as e:
        row = {"symbol": symbol, "error": f"{type(e).__name__}: {e}"[:200]}
    _scan_cache[key] = (time.time(), row)
    return row


@app.route("/api/scan")
def api_scan():
    syms = [x.strip().upper() for x in request.args.get("symbols", "QQQ,SPY").split(",") if x.strip()][:30]
    max_days = int(request.args.get("days", 7))
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lambda s: scan_one(s, max_days), syms))
    return jsonify({"rows": rows, "updated": datetime.now().strftime("%H:%M:%S")})


# ---------------------------------------------------------------- positions (read-only)
_pos_cache: dict = {}


@app.route("/api/positions")
def api_positions():
    hit = _pos_cache.get("p")
    if hit and time.time() - hit[0] < 20:
        return jsonify(hit[1])
    try:
        data = acct.demo() if DEMO else acct.snapshot(client)
        # an underlying with no quote: use the price from an option chain already loaded
        known = {}
        for k_, (_, ch) in list(_chain_cache.items()):
            known.setdefault(k_[0], ch.get("underlyingPrice"))
        for r in data.get("positions", []) + data.get("totals", []):
            if not r.get("undPrice") and known.get(r.get("underlying")):
                r["undPrice"] = known[r["underlying"]]
        for t in data.get("totals", []):
            if t.get("dollarDelta") is None and t.get("undPrice"):
                t["dollarDelta"] = t["delta"] * t["undPrice"]
    except Exception as e:  # noqa: BLE001
        text = f"{type(e).__name__}: {e}"
        if any(x in text for x in ("401", "403", "Forbidden")):
            text = ("Schwab refused account access. Make sure the 'Accounts and Trading Production' product "
                    "is on your app and log in again (delete schwab_token.json, then run start.bat).")
        return jsonify({"error": text[:300]}), 500
    data["updated"] = datetime.now().strftime("%H:%M:%S")
    _pos_cache["p"] = (time.time(), data)
    return jsonify(data)


# ---------------------------------------------------------------- flow estimate
@app.route("/api/flow")
def api_flow():
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    if streamer is None:
        return jsonify({"status": "off", "msg": "Live streaming is off, so there is no flow. Set \"streaming\": true in config.json."})
    out = streamer.flow.summary(symbol)
    out.update({"status": streamer.status, "msg": streamer.message, "updated": datetime.now().strftime("%H:%M:%S"),
                "perSide": FLOW_PER_SIDE, "exps": FLOW_EXPS})
    return jsonify(out)


# ---------------------------------------------------------------- level log
_bars_cache: dict = {}


def bars_for_day(symbol: str, day: str):
    key = (symbol, day)
    today = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date().isoformat()
    hit = _bars_cache.get(key)
    if hit and (day != today or time.time() - hit[0] < 60):   # today's bars refresh every minute
        return hit[1]
    d = datetime.fromisoformat(day)
    r = client.get_price_history_every_five_minutes(
        SYMBOL_MAP.get(symbol, symbol), start_datetime=d, end_datetime=d + timedelta(days=1),
        need_extended_hours_data=False)
    r.raise_for_status()
    bars = [{"time": c["datetime"] // 1000, "open": c["open"], "high": c["high"], "low": c["low"], "close": c["close"]}
            for c in r.json().get("candles", [])
            if cdl._et(c["datetime"]).date().isoformat() == day]
    _bars_cache[key] = (time.time(), bars)
    return bars


@app.route("/api/levellog")
def api_levellog():
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    max_days = int(request.args.get("days", 7))
    try:
        if DEMO:
            return jsonify(demo_levellog(max_days))
        et = datetime.now(cdl.ET) if cdl.ET else datetime.now()
        over = session_over_today()
        started = over or (et.hour * 60 + et.minute >= cdl.REG_OPEN)
        return jsonify(LEVELLOG.report(symbol, max_days, lambda day: bars_for_day(symbol, day),
                                       session_over=over, started=started))
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": f"{type(e).__name__}: {e}"[:300]}), 500


# ---------------------------------------------------------------- game plan
import plan as pln  # noqa: E402
TRACKER = pln.SetupTracker()
_ll_stats_cache: dict = {}


def session_phase():
    """('pre'|'open'|'mid'|'last'|'closed'|'holiday', minutes to the close or None, today's ET date)."""
    if DEMO:
        return "last", 15, "2026-11-25"
    now = datetime.now(timezone.utc)
    et = now.astimezone(cdl.ET) if cdl.ET else now.astimezone()
    today = et.date().isoformat()
    close = todays_close()
    if close is False or et.weekday() >= 5:
        return "holiday", None, today
    if close is None:   # market hours unknown: regular 16:00 ET
        close = et.replace(hour=16, minute=0, second=0, microsecond=0)
    m = et.hour * 60 + et.minute
    if m < cdl.REG_OPEN:
        return "pre", None, today
    left = (close - now).total_seconds() / 60
    if left <= 0:
        return "closed", None, today
    if m < cdl.REG_OPEN + 30:
        return "open", round(left), today
    if left <= 60:
        return "last", round(left), today
    return "mid", round(left), today


def level_stats(symbol, max_days):
    """Level-log hold rates for the star scores (cached 30 min)."""
    key = (symbol, max_days)
    hit = _ll_stats_cache.get(key)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    try:
        if DEMO:
            st = demo_levellog(max_days).get("stats", [])
        else:
            over = session_over_today()
            et = datetime.now(cdl.ET) if cdl.ET else datetime.now()
            started = over or (et.hour * 60 + et.minute >= cdl.REG_OPEN)
            st = LEVELLOG.report(symbol, max_days, lambda day: bars_for_day(symbol, day),
                                 session_over=over, started=started).get("stats", [])
    except Exception:  # noqa: BLE001 - stars still work without the log
        st = []
    _ll_stats_cache[key] = (time.time(), st)
    return st


@app.errorhandler(ValueError)
def bad_param(e):  # e.g. a non-numeric ?days= in a hand-typed URL
    return jsonify({"error": f"bad request: {e}"}), 400


@app.route("/api/plan")
def api_plan():
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    dmodel = "flow" if request.args.get("dealer") == "flow" else "standard"
    try:
        max_days = int(request.args.get("days", 7))
        phase, mins, today = session_phase()
        r = cached_build(symbol, max_days, tf="5m", dmodel=dmodel)
        # regular-session, completed 5-minute bars only (the bar still forming can't trigger a setup)
        now_ts = time.time()
        bars = [b for b in (r.get("candles") or []) if not b.get("ext") and (DEMO or b["time"] + 300 <= now_ts)]
        stats = level_stats(symbol, max_days)
        sb = pln.session_bars(bars, today) if phase in ("open", "mid", "last") else []
        zones = pln.build_zones(r, pln.vwap_of(sb) if sb else None, stats, phase, today)
        found = pln.detect_setups(r, bars, zones, phase, today)
        setups = TRACKER.update(symbol, today, found, bars) if phase in ("open", "mid", "last") else []
        out = pln.game_plan(r, bars, phase, today, stats, setups, mins)
        out["updated"] = r.get("updated")
        return jsonify(out)
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": friendly_error(e)}), 500


def demo_levellog(max_days):
    r = cached_build("QQQ", max_days)
    levels = lvl.levels_snapshot(r)
    bars, _ = cdl.demo("5m", r["spot"])
    days = {}
    for b in bars:
        days.setdefault(datetime.fromtimestamp(b["time"], timezone.utc).date().isoformat(), []).append(b)
    out = [{"date": d, "results": lvl.evaluate(levels, bs), "inProgress": False, "bars": len(bs)} for d, bs in days.items()]
    out.sort(key=lambda x: x["date"], reverse=True)
    return {"days": out, "stats": lvl.stats(out), "demo": True}


def main():
    global client, DEMO, streamer
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="use saved sample data, no Schwab login")
    ap.add_argument("--port", type=int, default=8050)
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to reach it from other machines (no login: LAN sees positions)")
    args = ap.parse_args()
    DEMO = args.demo
    if not DEMO:
        client = make_client()
        cfg = json.loads(CONFIG_PATH.read_text())
        global FLOW_PER_SIDE, FLOW_EXPS
        FLOW_PER_SIDE = int(cfg.get("flow_strikes_each_side", FLOW_PER_SIDE))
        FLOW_EXPS = int(cfg.get("flow_expirations", FLOW_EXPS))
        # the live stream is Schwab-only; with tastytrade the page refreshes on its normal 15-30s poll
        if cfg.get("streaming", True) and "tastytrade" not in cfg:  # needs the Accounts and Trading product on the Schwab app
            streamer = Streamer()
            streamer.start()
    else:
        streamer = DemoStreamer(636.57, int(datetime(2026, 11, 25, 14, 30, tzinfo=timezone.utc).timestamp()) + 389 * 60)
        streamer.start()
    url = f"http://127.0.0.1:{args.port}"
    print(f"GEX dashboard running at {url}  (Ctrl+C to stop)")
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    app.run(host=args.host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
