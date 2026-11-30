"""Live GEX dashboard - local web server.

Pulls option chains + prices from the Schwab Trader API (same data as
thinkorswim), computes dealer gamma exposure, serves http://127.0.0.1:8050

Run:  python server.py          (live, needs config.json + Schwab login)
      python server.py --demo   (sample data from 2026-11-25, no login)
"""
from __future__ import annotations

import argparse
import json
import math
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
import edge as edg
import futures as fut
import journal as jrn
import risk as rsk
import opps as opp
from datetime import date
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
CACHE_SECONDS = 10   # under the fastest page refresh (15s), so every refresh gets fresh data
TRADE_DAYS = 45        # expirations offered in the Trade view
TRADE_MAX_EXPS = 10

# Schwab symbols for indexes start with $
SYMBOL_MAP = {"SPX": "$SPX", "NDX": "$NDX", "RUT": "$RUT", "VIX": "$VIX", "XSP": "$XSP"}
# strikes to request each side of price: indexes have 5-25 pt strikes, so they need more
STRIKES = {"SPX": 200, "NDX": 200, "RUT": 160}


def strike_count_for(symbol, default=80):
    return STRIKES.get(symbol, default)

app = Flask(__name__, static_folder=str(HERE / "static"))
import phone as phn  # noqa: E402
PHONE = phn.PhoneAccess(HERE / "phone_access.json")   # off unless started with --phone
PHONE.install(app)
import logging
logging.getLogger("werkzeug").setLevel(logging.WARNING)   # don't print every request
_cache: dict = {}
_lock = threading.Lock()
client = None
DEMO = False
SOURCE = "schwab"   # data source from config.json: "schwab" (default) or "tastytrade"
SOURCES = {"schwab": "Schwab", "tastytrade": "tastytrade"}


def broker() -> str:
    """Display name of the active data source, for messages."""
    return SOURCES[SOURCE]


def data_source(cfg: dict) -> str:
    src = cfg.get("source") or ("tastytrade" if "tastytrade" in cfg else "schwab")   # a bare tastytrade block still works
    if src not in SOURCES:
        sys.exit(f'config.json: "source" must be one of {", ".join(SOURCES)}, not {src!r}')
    return src


# ---------------------------------------------------------------- data source (Schwab or tastytrade)
def make_client():
    if SOURCE == "tastytrade":
        tt = json.loads(CONFIG_PATH.read_text()).get("tastytrade") or {}
        if not tt.get("client_secret") or not tt.get("refresh_token"):
            sys.exit('config.json: "source" is "tastytrade" but the "tastytrade" block needs client_secret and '
                     "refresh_token (see README.md).")
        from tasty_client import TastyClient
        print("Connecting to tastytrade...")
        return TastyClient(tt["client_secret"], tt["refresh_token"])
    try:
        from schwab.auth import easy_client
    except ImportError:
        sys.exit("schwab-py is not installed. Run:  pip install -r requirements.txt")
    if not CONFIG_PATH.exists():
        sys.exit("config.json not found. Copy config.example.json to config.json "
                 "and put your Schwab app key and secret in it (see docs/USER_GUIDE.md).")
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
    if hit and time.time() - hit[0] < 10:     # under the fastest page refresh (15s)
        return hit[1]
    data = drop_expired(_fetch_chain(symbol, max_days, strike_count))
    _chain_cache[key] = (time.time(), data)
    return data


def _fetch_chain(symbol: str, max_days: int, strike_count: int) -> dict:
    from schwab.client import Client
    today = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date()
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
                self.flow.rebase()        # (re)connected: volume traded while disconnected isn't one trade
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
                        self.flow.rebase(want_opts - opt_sent)    # newly (re)added contracts start a fresh baseline
                        await sc.level_one_option_subs(sorted(want_opts), fields=ofields)
                        opt_sent = want_opts
                    try:
                        await asyncio.wait_for(sc.handle_message(), timeout=1.0)
                    except asyncio.TimeoutError:
                        pass
            except Exception as e:  # keep the dashboard running on the 15-30s refresh
                text = f"{type(e).__name__}: {e}"
                if is_token_error(text):
                    start_relogin("live stream: " + text[:100])
                    self.message = "Schwab login expired: log in on the page that opened, the stream reconnects by itself."
                elif any(x in text for x in ("401", "403", "Forbidden", "userPreference", "AssertionError")):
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
CANDLE_TTL = {"1m": 10, "5m": 30, "15m": 60, "30m": 60, "1h": 120, "4h": 300, "D": 600, "W": 1800, "M": 3600}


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
    today = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date()   # the market's date, not the PC's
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
          gsrc: str = "schwab", tf: str = "1m", volw: float = 0.0, ext: bool = False, dmodel: str = "standard",
          subscribe: bool = True) -> dict:
    """subscribe=False: don't point the live flow stream at this symbol (background scans)."""
    if DEMO:
        chain = json.loads(DEMO_PATH.read_text())
        now = datetime(2026, 11, 25, 20, 45, tzinfo=timezone.utc)
        dpos = demo_dealer(chain) if dmodel == "flow" else None
        ft = streamer.flow.today_by_contract() if dmodel == "flow" and streamer is not None else None
        result = gex.compute(chain, max_days=max_days, range_pct=range_pct, now=now, gamma_source=gsrc, vol_weight=volw,
                             dealer=dpos, flow_today=ft, charm_until=datetime(2026, 11, 25, 21, 0, tzinfo=timezone.utc))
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
                             dealer=dpos, flow_today=ft, charm_until=charm_horizon())
        if dmodel == "flow":
            result["dealerInfo"] = {"days": dst.get("days", 0), "day": dst.get("day")}
        if tf and subscribe:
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
def index():   # tells the page which data source is active, for labels
    html = (Path(app.static_folder) / "index.html").read_text(encoding="utf-8")
    tag = f'<script>window.BROKER = {json.dumps({"id": SOURCE, "name": broker(), "demo": DEMO})};</script>'
    return Response(html.replace("</head>", tag + "\n</head>", 1), mimetype="text/html")


@app.route("/manifest.webmanifest")
def manifest():   # lets phones add the dashboard to the home screen as an app
    m = {"name": "GEX Levels", "short_name": "GEX", "start_url": "/", "scope": "/", "display": "standalone",
         "background_color": "#0f1115", "theme_color": "#0f1115",
         "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                   {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"}]}
    return Response(json.dumps(m), mimetype="application/manifest+json")


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(app.static_folder, "icon-192.png", mimetype="image/png")


_last_good = {}


# ---------------------------------------------------------------- Schwab login (expired / invalid token)
TOKEN_ERRORS = ("token_invalid", "invalid_token", "InvalidTokenError", "refresh_token_authentication_error",
                "invalid_grant", "invalid_client", "OAuthError", "unauthorized_client")
TOKEN_MAX_DAYS = 7.0        # Schwab makes you log in again every 7 days
LOGIN = {"state": None, "msg": "", "started": 0.0, "done": 0.0}
_login_lock = threading.Lock()


def is_token_error(e) -> bool:
    text = e if isinstance(e, str) else f"{type(e).__name__}: {e}"
    return any(x in text for x in TOKEN_ERRORS)


LOGIN_HELP = ("Your Schwab login has expired (Schwab requires logging in again every 7 days, and a password change "
              "or a new login elsewhere can end it sooner). A Schwab login page has opened in your browser: log in "
              "and approve, then on the 127.0.0.1 security warning click Advanced, then Continue. The dashboard "
              "reconnects by itself, no restart needed.")


def start_relogin(reason="", manual=False):
    """Open the Schwab login page and swap in the new login when it's done (background; once at a time).
    After a login that wasn't completed, it doesn't reopen by itself for 30 minutes (the button always works)."""
    if DEMO or SOURCE != "schwab":   # tastytrade refreshes its own session
        return
    with _login_lock:
        if LOGIN["state"] == "running" and time.time() - LOGIN["started"] < 600:
            return
        if not manual and LOGIN["state"] == "failed" and time.time() - LOGIN["done"] < 1800:
            return
        LOGIN.update(state="running", msg=reason[:200], started=time.time())

    def work():
        global client
        try:
            from schwab.auth import client_from_login_flow
            cfg = json.loads(CONFIG_PATH.read_text())
            print("\nSchwab login needed (" + (reason or "token expired") + "). Opening the Schwab login page in your browser...")
            new = client_from_login_flow(cfg["app_key"], cfg["app_secret"], cfg.get("callback_url", "https://127.0.0.1:8182"),
                                         str(TOKEN_PATH), callback_timeout=600.0, interactive=False)
            client = new
            with _lock:
                _cache.clear()
                _last_good.clear()
            _chain_cache.clear()
            _pos_cache.clear()
            LOGIN.update(state="ok", msg="", done=time.time())
            print("Schwab login renewed. Reconnected.")
        except Exception as e:  # noqa: BLE001
            LOGIN.update(state="failed", msg=f"{type(e).__name__}: {e}"[:200], done=time.time())
            print("Schwab login failed:", LOGIN["msg"])

    threading.Thread(target=work, daemon=True).start()


def login_status() -> dict:
    out = {"state": LOGIN["state"], "msg": LOGIN["msg"], "demo": DEMO, "source": SOURCE}
    if DEMO or client is None or SOURCE != "schwab":
        return out
    try:
        age = float(client.token_age())
        out["ageHours"] = round(age / 3600, 1)
        out["expiresInHours"] = round(TOKEN_MAX_DAYS * 24 - age / 3600, 1)
    except Exception:  # noqa: BLE001 - older schwab-py / no metadata
        pass
    return out


@app.route("/api/login", methods=["GET", "POST"])
def api_login():
    if request.method == "POST":
        start_relogin("requested from the dashboard", manual=True)
    return jsonify(login_status())


def friendly_error(e: Exception) -> str:
    text = f"{type(e).__name__}: {e}"
    if SOURCE == "schwab" and is_token_error(text):
        start_relogin("Schwab said: " + text[:120])
        if LOGIN["state"] == "failed":
            return "Schwab login failed: " + LOGIN["msg"] + " Click \"Log in to Schwab\" to try again."
        return LOGIN_HELP
    if any(x in text for x in ("getaddrinfo", "11001", "Name or service not known", "nodename nor servname",
                               "ConnectError", "ConnectTimeout", "ReadTimeout", "Connection reset", "RemoteProtocolError")):
        return (f"Can't reach {broker()} right now (internet, Wi-Fi/VPN or DNS problem on this PC). "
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
    fresh = request.args.get("fresh") == "1"       # the ↻ button
    with _lock:
        hit = _cache.get(key)
        if hit and not fresh and time.time() - hit[0] < CACHE_SECONDS:
            return jsonify(hit[1])
    if fresh:   # also re-read the option chain instead of the 15-second copy
        for k in [k for k in list(_chain_cache) if k[0] == symbol]:
            _chain_cache.pop(k, None)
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
def cached_build(symbol, max_days, tf=None, dmodel="standard", subscribe=True):
    key = (symbol, max_days, 0.06, 80, "schwab", tf, 0.0, False, dmodel)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
    data = build(symbol, max_days, 0.06, 80, "schwab", tf, dmodel=dmodel, subscribe=subscribe)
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
        return jsonify({"error": friendly_error(e)}), 500


@app.route("/api/export")
def api_export():
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    max_days = int(request.args.get("days", 7))
    dmodel = "flow" if request.args.get("dealer") == "flow" else "standard"
    try:
        d = cached_build(symbol, max_days, dmodel=dmodel)
    except Exception as e:
        return jsonify({"error": friendly_error(e)}), 500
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
        return jsonify({"error": friendly_error(e)}), 500
    keep = ("symbol", "spot", "netGEX", "regime", "flip", "callWall", "putWall", "levels",
            "byStrike", "emBands", "pdh", "pdl", "atmIV", "events", "term",
            "vannaFlow", "charmFlow", "charmHours", "greekStrikes", "rolloff", "closeEst", "dealerModel")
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
        row = {"symbol": symbol, "error": friendly_error(e)[:200]}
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
    if hit and time.time() - hit[0] < 10:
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
        if is_token_error(text):
            text = friendly_error(e)
        elif SOURCE == "schwab" and any(x in text for x in ("401", "403", "Forbidden")):
            text = ("Schwab refused account access. Make sure the 'Accounts and Trading Production' product "
                    "is on your app and log in again (delete schwab_token.json, then run start.bat).")
        else:
            text = friendly_error(e)
        if hit:   # keep showing the last positions, marked as stale
            return jsonify({**hit[1], "stale": f"{text[:200]} Showing positions from {hit[1].get('updated')}."})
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
        return jsonify({"error": friendly_error(e)[:300]}), 500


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
        # ---- volatility check + edge tracker (never breaks the plan if they fail)
        try:
            out["vol"] = vol_now(symbol, r)
        except Exception:  # noqa: BLE001
            out["vol"] = None
        if not DEMO and phase in ("open", "mid", "last"):
            try:
                log_live_setups(symbol, max_days, setups, phase, out.get("vol"))
            except Exception as e:  # noqa: BLE001
                print(f"[edge] could not save a live setup: {type(e).__name__}: {e}")
        try:
            pos = out["regime"]["positive"]
            for s_ in out["setups"]:
                s_["edge"] = edge_badge(symbol, max_days, f"{s_['kind']}|{s_['side']}", s_.get("regime"))
            for sc in out["scenarios"]:
                if sc.get("edgeKind"):
                    sc["edge"] = edge_badge(symbol, max_days, sc["edgeKind"], "pos" if pos else "neg")
        except Exception as e:  # noqa: BLE001
            print(f"[edge] badges unavailable: {type(e).__name__}: {e}")
        return jsonify(out)
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": friendly_error(e)}), 500


# ---------------------------------------------------------------- edge tracker + volatility
EDGE = edg.EdgeBook(HIST_DIR)
_daily_cache: dict = {}
_vbars_cache: dict = {}
_live_table_cache: dict = {}


def daily_closes(symbol):
    """[(ET date, close)] for about the last 5 months (cached 30 min)."""
    hit = _daily_cache.get(symbol)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    if DEMO:
        rnd, px, out = random.Random(11), 600.0, []
        d0 = datetime(2026, 6, 1)
        for i in range(120):
            px *= math.exp(rnd.gauss(0, 0.011))
            out.append(((d0 + timedelta(days=i)).date().isoformat(), round(px, 2)))
    else:
        end = datetime.now(timezone.utc)
        r = client.get_price_history_every_day(SYMBOL_MAP.get(symbol, symbol), start_datetime=end - timedelta(days=160),
                                               end_datetime=end)
        r.raise_for_status()
        out = [(cdl._et(c["datetime"]).date().isoformat(), c["close"]) for c in r.json().get("candles", []) if c.get("close")]
    _daily_cache[symbol] = (time.time(), out)
    return out


def rv_before(symbol, day):
    closes = [c for d, c in daily_closes(symbol) if d < day][-31:]
    return edg.realized_vol(closes)


def vol_now(symbol, r):
    today = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date().isoformat()
    if DEMO:
        today = "2026-11-25"
    return edg.vol_state(edg.iv_of(r), rv_before(symbol, today))


def bars_with_volume(symbol, day):
    """(previous two sessions, that day's session) of regular 5-min bars with volume."""
    today = (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date().isoformat()
    hit = _vbars_cache.get((symbol, day))
    if hit and (day < today or time.time() - hit[0] < 60):
        return hit[1]
    d = datetime.fromisoformat(day)
    r = client.get_price_history_every_five_minutes(
        SYMBOL_MAP.get(symbol, symbol), start_datetime=d - timedelta(days=8), end_datetime=d + timedelta(days=1),
        need_extended_hours_data=False)
    r.raise_for_status()
    by_day: dict = {}
    for c in r.json().get("candles", []):
        et = cdl._et(c["datetime"])
        m = et.hour * 60 + et.minute
        if m < cdl.REG_OPEN or m >= 16 * 60:
            continue
        by_day.setdefault(et.date().isoformat(), []).append(
            {"time": c["datetime"] // 1000, "open": c["open"], "high": c["high"], "low": c["low"],
             "close": c["close"], "volume": c.get("volume") or 0})
    prev = [k for k in sorted(by_day) if k < day][-2:]
    out = ([b for k in prev for b in by_day[k]], by_day.get(day, []))
    if len(_vbars_cache) > 400:
        _vbars_cache.clear()
    _vbars_cache[(symbol, day)] = (time.time(), out)
    return out


def edge_report(symbol, max_days):
    return demo_edge()["report"] if DEMO else EDGE.report(symbol, max_days)


def edge_badge(symbol, max_days, typekey, regime):
    if DEMO:
        return edg.badge(demo_edge()["report"], typekey, regime, "demo")
    return EDGE.badge(symbol, max_days, typekey, regime)


def live_table(symbol, max_days):
    hit = _live_table_cache.get(symbol)
    if hit and time.time() - hit[0] < 20:
        return hit[1]
    chain = fetch_chain(symbol, max(max_days, TRADE_DAYS), strike_count_for(symbol))
    root = {"SPX": "SPXW", "NDX": "NDXP"}.get(symbol, symbol)
    t = trd.chain_table(chain, root, max_exps=TRADE_MAX_EXPS, close_dt=todays_close())
    _live_table_cache[symbol] = (time.time(), t)
    return t


def log_live_setups(symbol, max_days, setups, phase, vol):
    now = time.time()
    fresh = [s for s in setups if s["status"] == "active" and s["seen"] == s["time"] and now - (s["time"] + 300) <= 600]
    if not fresh:
        return
    close = todays_close()
    et = datetime.now(cdl.ET) if cdl.ET else datetime.now()
    close_ts = close.timestamp() if close else et.replace(hour=16, minute=0, second=0, microsecond=0).timestamp()
    open_ts = et.replace(hour=cdl.REG_OPEN // 60, minute=cdl.REG_OPEN % 60, second=0, microsecond=0).timestamp()
    table = None
    for s in fresh:
        sid = f"{symbol}|{et.date().isoformat()}|{s['kind']}|{s['side']}|{s['level']}|{s['time']}"
        if EDGE.has_live(symbol, max_days, sid):
            continue
        if table is None:
            table = live_table(symbol, max_days)
        end = s["time"] + 300
        tod = edg.tod_bucket((end - open_ts) / 60, ((close_ts or end) - end) / 60)
        ss = edg.pick_structures(s, table, now, close_ts)
        EDGE.log_live(symbol, max_days, s, phase, tod, (vol or {}).get("state"), ss)


_edge_threads: dict = {}


@app.route("/api/edge")
def api_edge():
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    try:
        max_days = int(request.args.get("days", 7))
        if DEMO:
            return jsonify(demo_edge())
        phase, _, today = session_phase()
        over = session_over_today()
        snaps = LEVELLOG.snapshots(symbol, max_days)
        done = EDGE.load(symbol, max_days)["days"]
        todo = [s for s in snaps[-60:] if s["date"] not in done and (s["date"] < today or (s["date"] == today and over))]
        th = _edge_threads.get((symbol, max_days))
        if todo and not (th and th.is_alive()):
            th = threading.Thread(target=EDGE.replay, daemon=True, args=(
                symbol, max_days, snaps, lambda d: bars_with_volume(symbol, d), lambda d: rv_before(symbol, d), today, over))
            _edge_threads[(symbol, max_days)] = th
            th.start()
        try:
            EDGE.resolve_live(symbol, max_days, lambda d: bars_with_volume(symbol, d)[1], today, over)
        except Exception as e:  # noqa: BLE001
            print(f"[edge] live results not updated: {type(e).__name__}: {e}")
        try:
            vol = vol_now(symbol, cached_build(symbol, max_days, tf="5m"))
        except Exception:  # noqa: BLE001
            vol = None
        job = dict(EDGE.jobs.get((symbol, max_days)) or {})
        return jsonify({"symbol": symbol, "report": EDGE.report(symbol, max_days), "pooled": EDGE.report("*", max_days),
                        "pooledSymbols": EDGE.symbols(max_days), "job": job, "vol": vol, "snapshots": len(snaps),
                        "minN": edg.MIN_N, "minNOpt": edg.MIN_N_OPT})
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": friendly_error(e)}), 500


_demo_edge = None


def demo_edge():
    """Made-up signals run through the real scoring code, so the Edge tab can be tried without a login."""
    global _demo_edge
    if _demo_edge:
        return _demo_edge
    rnd = random.Random(5)
    true = {"Bounce|long": (0.55, 0.30), "Rejection|short": (0.45, 0.05), "Breakout|long": (0.40, 0.25),
            "Breakdown|short": (0.30, -0.28), "Flip reclaim|long": (0.12, 0.2), "Flip loss|short": (0.10, -0.1),
            "Squeeze fired|long": (0.06, 0.1), "Squeeze fired|short": (0.04, 0.0)}
    sigs, t0 = [], int(datetime(2026, 9, 1, 14, 0, tzinfo=timezone.utc).timestamp())
    for day in range(60):
        for typ, (rate, mu) in true.items():
            for _ in range(3):
                if rnd.random() > rate:
                    continue
                kind, side = typ.split("|")
                rr = round(rnd.uniform(1.2, 3.0), 2)
                won = rnd.random() < (1 + mu) / (1 + rr)
                R = rr if won else (-1.0 if rnd.random() < 0.8 else round(rnd.uniform(-0.9, 0.6), 2))
                ts = t0 + day * 86400 + rnd.randint(0, 6) * 3600
                regime = rnd.choice(["pos", "pos", "neg"])
                s = {"symbol": "QQQ", "date": datetime.fromtimestamp(ts, timezone.utc).date().isoformat(), "time": ts,
                     "type": typ, "kind": kind, "side": side, "level": 600 + rnd.randint(-10, 10), "stars": rnd.choice([3, 3, 4, 5]),
                     "regime": regime, "tod": rnd.choice(["First hour", "Midday", "Last 2 hours"]),
                     "vol": rnd.choice(["rich", "fair", "fair", "cheap"]), "entry": 600.0, "stop": 599.0, "target": 600 + rr,
                     "rr": rr, "result": "target" if R == rr else "stopped" if R == -1 else "90 min", "R": R, "source": "replay"}
                if rnd.random() < 0.35:
                    s["options"] = {}
                    for name, risk, a, b0 in (("long", 250.0, 0.35, -0.12), ("debit", 180.0, 0.3, -0.03), ("credit", 320.0, 0.12, 0.02)):
                        p_ = max(-1.0, round(R * a + b0 + rnd.gauss(0, 0.3), 3))
                        s["options"][name] = {"pnl": round(p_ * risk, 2), "risk": risk, "pct": p_}
                    s["source"] = "replay + live"
                sigs.append(s)
    rep = edg.report(sigs)
    rep.update({"daysReplayed": 60, "daysNoData": 0, "livePending": 0})
    r = cached_build("QQQ", 7)
    _demo_edge = {"symbol": "QQQ (DEMO)", "report": rep, "pooled": rep, "pooledSymbols": ["QQQ"], "job": {},
                  "vol": edg.vol_state(edg.iv_of(r), rv_before("QQQ", "2026-11-25")), "snapshots": 60,
                  "minN": edg.MIN_N, "minNOpt": edg.MIN_N_OPT, "demo": True}
    return _demo_edge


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


# ---------------------------------------------------------------- charm horizon
def charm_horizon():
    """Charm is measured until today's close (before / during a session), else until the next session's close."""
    if not session_over_today():
        c = todays_close()
        if c:
            return c
        et = datetime.now(cdl.ET) if cdl.ET else datetime.now().astimezone()
        return et.replace(hour=16, minute=0, second=0, microsecond=0)
    ns = next_session()
    if ns:
        return ns[1]
    return datetime.now(timezone.utc) + timedelta(days=1)


# ---------------------------------------------------------------- IV skew and term structure
IV_DAYS = 60
IV_HIST = HIST_DIR / "iv_history.json"
_iv_cache: dict = {}


def iv_record(symbol, surf):
    """One reading per trading day (the first after 10:00 ET), to compare today's skew with recent days."""
    et = datetime.now(cdl.ET) if cdl.ET else datetime.now()
    if et.weekday() >= 5 or et.hour * 60 + et.minute < 600 or session_over_today():
        return
    day = et.date().isoformat()
    try:
        d = json.loads(IV_HIST.read_text())
    except (OSError, ValueError):
        d = {}
    s = d.setdefault(symbol, {})
    if day in s:
        return
    front = surf["term"][0]
    s[day] = {"atm30": surf.get("atm30"), "rr25": surf.get("rr25"), "front": front["atm"]}
    for k in sorted(s)[:-120]:
        s.pop(k, None)
    tmp = IV_HIST.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    tmp.replace(IV_HIST)


def iv_percentile(vals, x):
    vals = [v for v in vals if v is not None]
    if x is None or len(vals) < 5:
        return None
    return round(sum(1 for v in vals if v <= x) / len(vals), 2)


def demo_iv_chain():
    """The demo chain with a typical index smile (the saved sample has flat IVs)."""
    chain = json.loads(DEMO_PATH.read_text())
    spot = chain["underlyingPrice"]
    for key in ("callExpDateMap", "putExpDateMap"):
        for ek, strikes in chain[key].items():
            dte = int(ek.split(":")[1])
            for sk, cs in strikes.items():
                m = float(sk) / spot - 1
                for c in cs:
                    c["volatility"] = round((0.22 + 0.03 / (1 + dte) - 0.55 * m + 3.0 * m * m) * 100, 2)
    return chain


@app.route("/api/iv")
def api_iv():
    symbol = request.args.get("symbol", "QQQ").upper().strip()
    hit = _iv_cache.get(symbol)
    if hit and time.time() - hit[0] < 60:
        return jsonify(hit[1])
    try:
        if DEMO:
            surf = gex.iv_surface(demo_iv_chain(), now=datetime(2026, 11, 25, 20, 45, tzinfo=timezone.utc))
            surf["demo"] = True
            hist_rows = {f"2026-11-{d:02d}": {"atm30": 21 + (d % 5) * 0.6, "rr25": 3.0 + (d % 4) * 0.5, "front": 23 + (d % 3)}
                         for d in range(3, 25) if datetime(2026, 11, d).weekday() < 5}
        else:
            chain = fetch_chain(symbol, IV_DAYS, strike_count_for(symbol))
            surf = gex.iv_surface(chain)
            try:
                iv_record(symbol, surf)
            except OSError:
                pass
            try:
                hist_rows = json.loads(IV_HIST.read_text()).get(symbol, {})
            except (OSError, ValueError):
                hist_rows = {}
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": friendly_error(e)}), 500
    days = sorted(hist_rows)[-60:]
    surf["history"] = [{"day": d, **hist_rows[d]} for d in days]
    surf["pct"] = {"rr25": iv_percentile([hist_rows[d].get("rr25") for d in days], surf.get("rr25")),
                   "atm30": iv_percentile([hist_rows[d].get("atm30") for d in days], surf.get("atm30"))}
    surf["symbol"] = symbol
    surf["updated"] = datetime.now().strftime("%H:%M:%S")
    _iv_cache[symbol] = (time.time(), surf)
    return jsonify(surf)


# ---------------------------------------------------------------- futures levels
FUT_OFFSETS = fut.OffsetBook(HIST_DIR / "futures_offsets.json")
_fut_cache: dict = {}


def is_rth() -> bool:
    return session_phase()[0] in ("open", "mid", "last")


@app.route("/api/futures")
def api_futures():
    max_days = int(request.args.get("days", 7))
    hit = _fut_cache.get(max_days)
    if hit and time.time() - hit[0] < 30:
        return jsonify(hit[1])
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    out = {"futures": [], "rth": True if DEMO else is_rth()}
    if DEMO:
        g = cached_build("QQQ", max_days)
        quotes = {"/NQ": {"quote": {"lastPrice": 23561.25}}, "QQQ": {"quote": {"lastPrice": g["spot"]}}}
        demo_note = "Sample data: only QQQ is in the demo, so ES and the NDX source are left out."
    else:
        try:
            r = client.get_quotes(["/ES", "/NQ", "$SPX", "$NDX", "SPY", "QQQ"])
            r.raise_for_status()
            quotes = r.json() or {}
        except Exception as e:  # noqa: BLE001
            return jsonify({"error": "Quotes unavailable: " + friendly_error(e)}), 500
        demo_note = None
    for root, (micro, sources) in fut.PAIRS.items():
        fq = fut.find_quote(quotes, "/" + root)
        fpx = fut.quote_price(fq)
        item = {"root": root, "micro": micro, "price": fpx, "sources": []}
        if fpx is None:
            item["error"] = (f"No /{root} quote from {broker()}. Futures quotes need futures market data on your "
                             f"{broker()} account.")
        for src, method in sources:
            if DEMO and src != "QQQ":
                continue
            row = {"source": src, "method": method}
            try:
                g = cached_build(src, max_days)
                spx = fut.quote_price(quotes.get(fut.QUOTE_SYMBOL.get(src, src))) or g["spot"]
                val, info = fut.offset_for(FUT_OFFSETS, root, src, method, fpx, spx, out["rth"] or DEMO)
                row.update({"srcPrice": spx, "offset": None if val is None else round(val, 4 if method == "ratio" else 2),
                            "offsetInfo": info, "netGEX": g["netGEX"], "regime": g["regime"]})
                if val is not None:
                    lv = fut.map_levels(g, method, val)
                    row["levels"] = lv
                    row["thinkscript"] = fut.thinkscript(root, src, lv, stamp)
                    row["pine"] = fut.pine(root, src, lv, stamp)
                else:
                    row["error"] = info.get("error", "no offset")
            except Exception as e:  # noqa: BLE001
                row["error"] = friendly_error(e)
            item["sources"].append(row)
        if item["sources"] or not DEMO:
            out["futures"].append(item)
    out["note"] = demo_note
    out["updated"] = datetime.now().strftime("%H:%M:%S")
    _fut_cache[max_days] = (time.time(), out)
    return jsonify(out)


# ---------------------------------------------------------------- trade journal + risk guard
JOURNAL = jrn.Journal(HIST_DIR)
RISK = rsk.RiskGuard(HIST_DIR / "risk.json")
_jr = {"t": 0.0, "err": None}
_jr_lock = threading.Lock()
JOURNAL_LOOKBACK_DAYS = 60


_edge_live_cache: dict = {}


def edge_live(p):
    """The live setups saved in an edge file (cached until the file changes)."""
    try:
        mt = p.stat().st_mtime
    except OSError:
        return []
    hit = _edge_live_cache.get(p)
    if hit and hit[0] == mt:
        return hit[1]
    try:
        live = json.loads(p.read_text()).get("live", [])
    except (OSError, ValueError):
        live = []
    _edge_live_cache[p] = (mt, live)
    return live


def match_setup(und, ts, dirn):
    """A dashboard setup on this underlying that fired just before the fill, in the same direction."""
    best = None
    for p in HIST_DIR.glob(f"edge_{und}_*d.json"):
        for x in edge_live(p):
            end = x["time"] + 300
            if not (end - 60 <= ts <= end + 20 * 60):
                continue
            sdir = "bullish" if x.get("side") == "long" else "bearish" if x.get("side") == "short" else None
            if sdir != dirn:
                continue
            if best is None or x["time"] > best["time"]:
                best = x
    return best


def journal_context(f):
    und, ts, day = f["underlying"], f["time"], f["date"]
    ctx = {}
    best = None
    for p in HIST_DIR.glob(f"{und}_{day}_*d.jsonl"):
        for r in HISTORY._load(p):
            if r["t"] <= ts + 60 and ts - r["t"] <= 900 and (best is None or r["t"] > best["t"]):
                best = r
    if best:
        sp, fl = best.get("spot"), best.get("flip")
        ctx.update({"regime": "positive" if (best.get("net") or 0) >= 0 else "negative", "net": best.get("net"),
                    "spot": sp, "flip": fl, "callWall": best.get("callWall"), "putWall": best.get("putWall")})
        if sp and fl:
            ctx["aboveFlip"] = sp >= fl
            ctx["flipDistPct"] = round((sp / fl - 1) * 100, 2)
        walls = [w for w in (best.get("callWall"), best.get("putWall")) if w]
        if sp and walls:
            w = min(walls, key=lambda x: abs(x - sp))
            ctx["nearestWall"] = w
            ctx["wallDistPct"] = round((w / sp - 1) * 100, 2)
    sig = match_setup(und, ts, jrn.direction(f.get("cp"), f["qty"]))
    if sig:
        ctx["setup"] = {k: sig.get(k) for k in ("kind", "side", "level", "stars", "time", "rr")}
        if sig.get("vol"):
            ctx["vol"] = sig["vol"]
    if not ctx.get("vol") and time.time() - ts < 1800:
        with _lock:
            cands = [(v[0], v[1]) for k, v in _cache.items() if k[0] == und]
        if cands:
            r = max(cands, key=lambda x: x[0])[1]
            try:
                ctx["vol"] = vol_now(und, r).get("state")
            except Exception:  # noqa: BLE001
                pass
    return ctx


def demo_journal_fills():
    """A few sample trades (11/24-11/25 QQQ) so the Journal tab can be tried in --demo."""
    def tx(aid, iso, sym, qty, price, oid):
        return {"activityId": aid, "orderId": oid, "time": iso, "type": "TRADE", "status": "VALID",
                "transferItems": [
                    {"instrument": {"assetType": "CURRENCY", "symbol": "CURRENCY_USD"}, "cost": -0.65 * abs(qty), "feeType": "COMMISSION"},
                    {"instrument": {"assetType": "OPTION", "symbol": sym, "underlyingSymbol": "QQQ"},
                     "amount": qty, "price": price, "cost": -qty * price * 100}]}
    raw = [
        tx(1, "2026-11-24T14:52:00+0000", "QQQ   261124C00630000", 2, 2.10, 11), tx(2, "2026-11-24T15:31:00+0000", "QQQ   261124C00630000", -2, 3.05, 12),
        tx(3, "2026-11-24T17:05:00+0000", "QQQ   261124P00628000", 3, 1.40, 13), tx(4, "2026-11-24T17:44:00+0000", "QQQ   261124P00628000", -3, 0.80, 14),
        tx(5, "2026-11-24T20:41:00+0000", "QQQ   261124C00632000", 5, 0.45, 15), tx(6, "2026-11-24T20:55:00+0000", "QQQ   261124C00632000", -5, 0.05, 16),
        tx(7, "2026-11-25T14:41:00+0000", "QQQ   261125P00634000", 2, 2.60, 17), tx(8, "2026-11-25T15:12:00+0000", "QQQ   261125P00634000", -2, 4.10, 18),
        tx(9, "2026-11-25T16:20:00+0000", "QQQ   261128C00645000", -4, 1.20, 19), tx(10, "2026-11-25T19:02:00+0000", "QQQ   261128C00645000", 4, 0.70, 20),
        tx(11, "2026-11-25T19:30:00+0000", "QQQ   261127C00640000", 2, 3.85, 21),
    ]
    fills = jrn.parse_transactions(raw, "…1234")
    ctxs = [{"regime": "positive", "aboveFlip": True, "flipDistPct": 0.4, "setup": {"kind": "Bounce", "side": "long", "level": 627.5, "stars": 4}, "vol": "fair"},
            {}, {"regime": "negative", "aboveFlip": False, "flipDistPct": -0.6, "setup": {"kind": "Breakdown", "side": "short", "level": 629, "stars": 3}, "vol": "cheap"}, {},
            {"regime": "positive", "aboveFlip": True, "flipDistPct": 0.2, "vol": "rich"}, {},
            {"regime": "negative", "aboveFlip": False, "flipDistPct": -0.9, "setup": {"kind": "Flip loss", "side": "short", "level": 636, "stars": 3}, "vol": "fair"}, {},
            {"regime": "positive", "aboveFlip": True, "flipDistPct": 0.3, "vol": "rich"}, {},
            {"regime": "positive", "aboveFlip": True, "flipDistPct": 0.5, "setup": {"kind": "Bounce", "side": "long", "level": 634, "stars": 5}, "vol": "fair"}]
    for f, c in zip(fills, ctxs):
        f["ctx"] = c
    return fills


def journal_refresh(force=False):
    """Pull new fills from Schwab (at most once a minute). Errors are kept and shown, not raised."""
    with _jr_lock:
        if not force and time.time() - _jr["t"] < 60:
            return
        _jr["t"] = time.time()
    if DEMO:
        if not JOURNAL.fills():
            fills = demo_journal_fills()
            JOURNAL.add([{k: v for k, v in f.items() if k != "ctx"} for f in fills],
                        lambda f, m={x["id"]: x["ctx"] for x in fills}: m.get(f["id"], {}))
        _jr["err"] = None
        return
    try:
        from schwab.client import Client
        r = client.get_account_numbers()
        r.raise_for_status()
        accts = r.json() or []
        st = JOURNAL.state()
        now = datetime.now(timezone.utc)
        last = st.get("lastFetch")
        start = now - timedelta(days=JOURNAL_LOOKBACK_DAYS) if not last else \
            datetime.fromtimestamp(max(last - 2 * 86400, now.timestamp() - 300 * 86400), timezone.utc)
        for a in accts:
            num = str(a.get("accountNumber", ""))
            tr = client.get_transactions(a["hashValue"], start_date=start, end_date=now,
                                         transaction_types=[Client.Transactions.TransactionType.TRADE])
            tr.raise_for_status()
            JOURNAL.add(jrn.parse_transactions(tr.json() or [], "…" + num[-4:] if num else "?"), journal_context)
        JOURNAL.set_state(lastFetch=now.timestamp())
        _jr["err"] = None
    except Exception as e:  # noqa: BLE001
        text = friendly_error(e)
        if SOURCE == "schwab" and any(x in text for x in ("401", "403", "Forbidden")):
            text = ("Schwab refused account access. Make sure the 'Accounts and Trading Production' product is on "
                    "your app and log in again (delete schwab_token.json, then run start.bat).")
        _jr["err"] = text


def close_for_day(day: str):
    try:
        d = datetime.fromisoformat(day).date()
    except ValueError:
        return (16, 0)
    hd = cdl.early_closes(d, d) or {}
    m = hd.get(d)
    return (m // 60, m % 60) if m else (16, 0)


def position_marks():
    hit = _pos_cache.get("p")
    if not hit:
        return {}
    return {r["symbol"]: r.get("mark") for r in hit[1].get("positions", []) if r.get("mark") is not None}


def today_et() -> str:
    if DEMO:
        return "2026-11-25"
    return (datetime.now(cdl.ET) if cdl.ET else datetime.now()).date().isoformat()


@app.route("/api/journal", methods=["GET"])
def api_journal():
    journal_refresh(force=request.args.get("refresh") == "1")
    days = request.args.get("range", "30")
    risk_s = {**RISK.settings(), "hits": RISK.hits()}
    try:
        done, still = JOURNAL.trades(risk_s, close_for_day, position_marks())
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": f"Journal could not be read: {type(e).__name__}: {e}"[:300]}), 500
    if days != "all":
        try:
            n = int(days)
        except ValueError:
            n = 30
        cutoff = (datetime.fromisoformat(today_et()) - timedelta(days=n)).date().isoformat()
        done = [t for t in done if t["date"] >= cutoff]
    return jsonify({"trades": done[:500], "open": still, "stats": jrn.stats(done), "error": _jr["err"],
                    "risk": RISK.settings(), "demo": DEMO, "updated": datetime.now().strftime("%H:%M:%S")})


@app.route("/api/journal/note", methods=["POST"])
def api_journal_note():
    body = request.get_json(silent=True) or {}
    tid = str(body.get("id") or "")[:80]
    if not tid:
        return jsonify({"error": "missing id"}), 400
    JOURNAL.set_note(tid, str(body.get("text") or ""))
    return jsonify({"ok": True})


def risk_status():
    day = today_et()
    day_pl = None
    if not RISK.settings()["enabled"]:   # off: no Schwab calls
        return {**RISK.evaluate(day, None, 0), "plSource": "", "journalError": None,
                "updated": datetime.now().strftime("%H:%M:%S")}
    try:
        hit = _pos_cache.get("p")
        if not hit or time.time() - hit[0] > 10:
            data = acct.demo() if DEMO else acct.snapshot(client)
            data["updated"] = datetime.now().strftime("%H:%M:%S")
            _pos_cache["p"] = (time.time(), data)
        else:
            data = hit[1]
        accts = data.get("accounts", [])
        if accts and all(a.get("dayChange") is not None for a in accts):
            day_pl = sum(a["dayChange"] for a in accts)
            src = "account value change"
        else:
            day_pl = sum(a.get("dayPL", 0) for a in accts) if accts else None
            src = "open positions only"
    except Exception as e:  # noqa: BLE001
        src = "unavailable: " + friendly_error(e)[:120]
    journal_refresh()
    try:
        done, still = JOURNAL.trades()
        trades = len({t["id"] for t in done + still if t["date"] == day})
    except Exception:  # noqa: BLE001
        trades = 0
    st = RISK.evaluate(day, day_pl, trades)
    st["plSource"] = src
    st["journalError"] = _jr["err"]
    st["updated"] = datetime.now().strftime("%H:%M:%S")
    return st


@app.route("/api/risk", methods=["GET", "POST"])
def api_risk():
    if request.method == "POST":
        RISK.update(request.get_json(silent=True) or {})
    return jsonify(risk_status())


# ---------------------------------------------------------------- opportunity scanner
OPP_SETTINGS = HIST_DIR / "opps_settings.json"
OPP_LATEST = HIST_DIR / "opps_latest.json"
OPP_LOG = HIST_DIR / "opps_log.json"
DAILY_DIR = HIST_DIR / "daily"
OPP_DEFAULTS = {"minProb": 0.60, "minTrades": 20, "minExp": 0.05, "maxTop": 5, "dayScan": True, "movers": True}
MOVERS_MAX = 30
DAY_LIQUID = ["SPY", "QQQ", "IWM", "NVDA", "TSLA", "AAPL", "AMD", "META", "MSFT", "AMZN", "GOOGL", "AVGO", "PLTR",
              "MU", "NFLX", "COIN", "SMCI", "MSTR", "XSP", "SPX"]
DAY_MAX = 15
_opp_lock = threading.Lock()          # one scan at a time
_opp_log_lock = threading.Lock()      # the pick log file
OPP = {"state": "idle", "progress": "", "lastSwing": None, "lastDay": None, "error": None, "result": None,
       "force": set(), "day": {}, "watchlist": None}
_bt_cache: dict = {}
_daily_mem: dict = {}
_last_hist_call = [0.0]


def opp_settings():
    try:
        d = json.loads(OPP_SETTINGS.read_text())
    except (OSError, ValueError):
        d = {}
    return {k: d.get(k, v) for k, v in OPP_DEFAULTS.items()}


def opp_save_settings(body):
    s = opp_settings()
    def num(k, lo, hi, cast=float):
        if k in body:
            try:
                v = cast(body[k])
                if v == v:
                    s[k] = min(hi, max(lo, v))
            except (TypeError, ValueError):
                pass
    num("minProb", 0.0, 0.99)
    num("minTrades", 1, 500, int)
    num("minExp", -1.0, 3.0)
    num("maxTop", 1, 20, int)
    if "dayScan" in body:
        s["dayScan"] = bool(body["dayScan"])
    if "movers" in body:
        s["movers"] = bool(body["movers"])
    tmp = OPP_SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(s))
    tmp.replace(OPP_SETTINGS)
    return s


def opp_watchlist():
    cfg = {}
    try:
        cfg = json.loads(CONFIG_PATH.read_text())
    except (OSError, ValueError):
        pass
    path, syms = opp.find_watchlist(HERE, cfg.get("watchlist_file"))
    if not syms:
        return None, [s.strip() for s in "QQQ, SPY, IWM, NVDA, MRVL, TSLA, AAPL, MSFT, AMZN, META, GOOGL, AMD".split(",")]
    return path, syms


def et_now():
    return datetime.now(cdl.ET) if cdl.ET else datetime.now()


# ---- data: daily bars (5 years, cached on disk once per day), quotes, chains
def daily_bars(symbol):
    """~5.5 years of daily bars, oldest first. Refetched at most once per session (after the close)."""
    DAILY_DIR.mkdir(exist_ok=True)
    safe = "".join(ch if ch.isalnum() else "_" for ch in symbol)
    path = DAILY_DIR / f"{safe}.json"
    today = et_now().date()
    over = session_over_today()
    hit = _daily_mem.get(symbol)
    if hit is None and path.exists():
        try:
            hit = json.loads(path.read_text())
        except (OSError, ValueError):
            hit = None
    if hit:
        fday = hit.get("day")
        fresh = fday == today.isoformat() and (not over or hit.get("afterClose"))
        if fresh:
            _daily_mem[symbol] = hit
            return hit["bars"]
    # throttle: stay well inside Schwab's request limits while scanning ~200 symbols
    wait = 0.5 - (time.time() - _last_hist_call[0])
    if wait > 0:
        time.sleep(wait)
    _last_hist_call[0] = time.time()
    end = datetime.now()
    r = client.get_price_history_every_day(SYMBOL_MAP.get(symbol, symbol), start_datetime=end - timedelta(days=int(365.25 * 5.6)),
                                           end_datetime=end)
    r.raise_for_status()
    cs = (r.json() or {}).get("candles") or []
    bars = [{"time": int(c["datetime"] // 1000), "open": c["open"], "high": c["high"], "low": c["low"],
             "close": c["close"], "volume": c.get("volume") or 0} for c in cs if c.get("close")]
    if not bars:
        raise ValueError(f"no price history from {broker()}")
    rec = {"day": today.isoformat(), "afterClose": bool(over), "bars": bars}
    _daily_mem[symbol] = rec
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec))
        tmp.replace(path)
    except OSError:
        pass
    return bars


def live_quotes(symbols):
    out = {}
    for i in range(0, len(symbols), 100):
        part = symbols[i:i + 100]
        try:
            r = client.get_quotes([SYMBOL_MAP.get(s, s) for s in part])
            r.raise_for_status()
            q = r.json() or {}
        except Exception as e:  # noqa: BLE001
            print("[opps] quotes unavailable:", e)
            continue
        for s in part:
            px = fut.quote_price(q.get(SYMBOL_MAP.get(s, s)))
            if px:
                out[s] = px
    return out


# ---- demo data (deterministic): daily random walks + Black-Scholes chains
DEMO_NOW = datetime(2026, 11, 25, 20, 45, tzinfo=timezone.utc)


def demo_daily(symbol):
    rnd = random.Random(sum(ord(ch) * (i + 1) for i, ch in enumerate(symbol)))
    px = rnd.uniform(40, 400)
    vol = rnd.uniform(0.012, 0.03)
    drift = rnd.uniform(-0.0004, 0.0009)
    bars, d = [], datetime(2021, 6, 1)
    end = datetime(2026, 11, 24)
    while d <= end:
        if d.weekday() < 5:
            o = px * (1 + rnd.gauss(0, vol * 0.3))
            c = o * (1 + rnd.gauss(drift, vol))
            h = max(o, c) * (1 + abs(rnd.gauss(0, vol * 0.5)))
            lo = min(o, c) * (1 - abs(rnd.gauss(0, vol * 0.5)))
            v = rnd.uniform(3e6, 12e6) * (2.2 if abs(c / o - 1) > 1.8 * vol else 1)
            bars.append({"time": int(datetime(d.year, d.month, d.day, 5, tzinfo=timezone.utc).timestamp()),
                         "open": round(o, 2), "high": round(h, 2), "low": round(lo, 2), "close": round(c, 2), "volume": int(v)})
            px = c
        d += timedelta(days=1)
    return bars


def demo_chain(symbol, spot, iv, now=DEMO_NOW):
    """A Schwab-format chain priced with Black-Scholes (skewed IV), dailies 0-2 days and Fridays to 60 days."""
    step = 1 if spot < 100 else 2.5 if spot < 250 else 5
    center = round(spot / step) * step
    exps = []
    d = now.date()
    for i in range(0, 62):
        x = d + timedelta(days=i)
        if x.weekday() < 5 and (i <= 2 or x.weekday() == 4) and x not in (date(2026, 11, 26), date(2026, 12, 25)):
            exps.append(x)
    cm, pm = {}, {}
    for e in exps:
        exp_dt = datetime(e.year, e.month, e.day, 21, 0, tzinfo=timezone.utc)
        t = max((exp_dt - now).total_seconds() / (365 * 86400), 1e-4)
        key = f"{e.isoformat()}:{(e - d).days}"
        cm[key], pm[key] = {}, {}
        for j in range(-25, 26):
            k = center + j * step
            if k <= 0:
                continue
            m = k / spot - 1
            for side, mp in (("C", cm), ("P", pm)):
                v = max(0.05, iv - 0.6 * m + 2.0 * m * m)
                prc = opp.bs_price(spot, k, t, v, side == "C", r=0.0)
                spr = max(0.01, round(0.012 * prc + 0.01, 2))
                rnd = random.Random(int(k * 100) + len(key) * 7 + (1 if side == "C" else 2))
                oi = int(rnd.uniform(200, 4000) * math.exp(-abs(m) * 12))
                mp[key][f"{k:.1f}"] = [{"putCall": "CALL" if side == "C" else "PUT",
                                        "symbol": gex.osi_symbol(symbol, e.isoformat(), side, k),
                                        "bid": round(max(0.0, prc - spr / 2), 2), "ask": round(prc + spr / 2, 2),
                                        "mark": round(prc, 2), "last": round(prc, 2), "volatility": round(v * 100, 2),
                                        "openInterest": oi, "totalVolume": int(oi * rnd.uniform(0.1, 1.6)),
                                        "strikePrice": float(k), "expirationDate": exp_dt.isoformat().replace("+00:00", "Z"),
                                        "daysToExpiration": (e - d).days, "multiplier": 100.0, "nonStandard": False}]
    return {"symbol": symbol, "underlyingPrice": spot, "underlying": {"last": spot},
            "callExpDateMap": cm, "putExpDateMap": pm}


# ---- the scans
def _backtest_cached(symbol, bars):
    key = (symbol, bars[-1]["time"], len(bars))
    hit = _bt_cache.get(symbol)
    if hit and hit[0] == key:
        return hit[1]
    bt = opp.backtest(bars)
    _bt_cache[symbol] = (key, bt)
    return bt


def _contract_chain(symbol, days):
    if DEMO:
        return None
    return fetch_chain(symbol, days, strike_count_for(symbol, 50))


def build_trade(sym, setup, side, kind, price, stop_u, t1_u, t2_u, hold_days, chain, st, mkt, rel_vol, confluence,
                why, settings, now=None, warn=None):
    """Turn an underlying setup into a full option trade (or a 'watching' row with the reason it didn't qualify)."""
    call = side == "long"
    item = {"symbol": sym, "setup": setup, "side": side, "dir": "CALL" if call else "PUT", "type": kind,
            "under": {"price": round(price, 2), "stop": round(stop_u, 2), "t1": round(t1_u, 2), "t2": round(t2_u, 2)},
            "hold": hold_days, "why": why, "warnings": list(warn or []), "record": st}
    rows = opp.chain_rows(chain, now)
    if kind == "swing":
        c, why_not = opp.pick_contract(rows, price, call, 14, 50, 30, 0.65, min_oi=100)
    else:
        et = (now or datetime.now(timezone.utc)).astimezone(cdl.ET) if cdl.ET else et_now()
        pref = 0 if et.hour < 13 else 1
        c, why_not = opp.pick_contract(rows, price, call, 0, 3, pref, 0.55, min_oi=300)
    if not c:
        item["reason"] = why_not
        return item
    if kind == "swing":
        ys, y1, y2 = opp.years(1), opp.years(max(1, hold_days / 3)), opp.years(max(1, hold_days / 2))
    else:
        mins = 525600.0
        ys, y1, y2 = 30 / mins, 45 / mins, 90 / mins
    plan = opp.option_plan(c, price, call, stop_u, t1_u, t2_u, ys, y1, y2, sym)
    item["contract"] = {"symbol": c["sym"], "tos": trd.tos_symbol({"symbol": c["sym"]}, sym) if c.get("sym") else None,
                        "strike": c["strike"], "exp": c["exp"], "dte": c["dte"], "bid": c["bid"], "ask": c["ask"],
                        "iv": round(c["iv"] * 100, 1), "delta": c.get("bsDelta"), "oi": c["oi"], "vol": c["vol"]}
    if not plan:
        item["reason"] = "the option's targets don't clear its stop after time decay"
        return item
    item["plan"] = plan
    days = hold_days if kind == "swing" else 90 / 390
    odds = opp.market_odds(price, t2_u, stop_u, c["iv"], days)
    item["marketOdds"] = odds
    # events (earnings etc.) priced before the chosen expiration
    try:
        frows = gex.flatten_chain(chain, 60, now)
        ev = gex.detect_events(gex.term_structure(frows, price), price)
        hit = [e for e in ev if e.get("by") and e["by"] <= c["exp"]]
        if hit:
            item["warnings"].append(f"Event priced in by {hit[0]['by']} (earnings or news): extra move ±{hit[0].get('move', '?')}")
            item["event"] = True
    except Exception:  # noqa: BLE001
        pass
    flow = opp.flow_read(rows, call)
    item["flow"] = flow
    aligned = None if mkt.get("trend") in (None, "mixed", "unknown") else (mkt["trend"] == "up") == call
    item["aligned"] = aligned
    if aligned is False:
        item["warnings"].append(f"Against the market trend (SPY {mkt['trend']})")
    p_bt = (st or {}).get("win")
    n = (st or {}).get("n") or 0
    probs = [x for x in (p_bt, odds) if x is not None]
    prob = min(probs) if probs else None
    item["prob"] = prob
    if prob is None:
        item["reason"] = "no probability estimate"
        return item
    ev_, sc = opp.score(prob, plan, n, (st or {}).get("exp"), aligned, flow.get("agrees"), rel_vol, confluence)
    item["ev"], item["score"] = ev_, sc
    item["scored"] = True
    return qualify(item, settings)


def qualify(item, settings):
    """Apply the filters to a priced trade (also re-run on every view, so changed filters apply at once)."""
    if not item.get("scored"):
        return item                       # never priced (missed entry, no contract...): keeps its reason
    st = item.get("record") or {}
    n, p_bt, odds = st.get("n") or 0, st.get("win"), item.get("marketOdds")
    reasons = []
    if n < settings["minTrades"]:
        reasons.append(f"only {n} past trades (needs {settings['minTrades']})")
    if p_bt is not None and p_bt < settings["minProb"]:
        reasons.append(f"track record {p_bt:.0%} under {settings['minProb']:.0%}")
    if odds is not None and odds < settings["minProb"]:
        reasons.append(f"market odds {odds:.0%} under {settings['minProb']:.0%}")
    if st.get("exp") is not None and st["exp"] < settings["minExp"]:
        reasons.append(f"average result {st['exp']:+.2f}R too low")
    if item.get("ev") is not None and item["ev"] <= 0:
        reasons.append("negative expected value on the option")
    if item.get("event"):
        reasons.append("event before expiration")
    item["reason"] = "; ".join(reasons) if reasons else None
    item["qualified"] = not reasons
    return item


# ---- today's top movers (Schwab /movers): added to the swing scan so a stock that suddenly gets active isn't missed
def _mover_pct(m):
    """% change, worked out from the price and the change (avoids guessing the API's units)."""
    try:
        last, chg = float(m.get("lastPrice")), float(m.get("netChange"))
        prev = last - chg
        return round(chg / prev * 100, 2) if prev > 0 else None
    except (TypeError, ValueError):
        return None


def fetch_movers():
    """Top 10 by % up, % down and volume on the S&P 500 and Nasdaq Composite -> {symbol: info}."""
    if SOURCE != "schwab":   # movers are a Schwab-only endpoint
        return {}
    from schwab.client import Client
    out = {}
    for idx in (Client.Movers.Index.SPX, Client.Movers.Index.COMPX):
        for order, label in ((Client.Movers.SortOrder.PERCENT_CHANGE_UP, "top gainer"),
                             (Client.Movers.SortOrder.PERCENT_CHANGE_DOWN, "top loser"),
                             (Client.Movers.SortOrder.VOLUME, "top volume")):
            try:
                r = client.get_movers(idx, sort_order=order)
                r.raise_for_status()
                rows = (r.json() or {}).get("screeners") or []
            except Exception as e:  # noqa: BLE001
                print("[opps] movers unavailable:", friendly_error(e)[:120])
                continue
            for m in rows:
                sym = str(m.get("symbol") or "").upper()
                if not sym or not sym[0].isalpha() or len(sym) > 6:
                    continue
                cur = out.setdefault(sym, {"symbol": sym, "why": [], "pct": _mover_pct(m), "volume": m.get("volume") or m.get("totalVolume")})
                if label not in cur["why"]:
                    cur["why"].append(label)
    return out


MOVERS_DIR = HIST_DIR


def day_movers(today, refresh=True):
    """Movers seen today, collected across the session's scans (so the after-close scan still has them)."""
    path = MOVERS_DIR / f"movers_{today.isoformat()}.json"
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        saved = {}
    if refresh and not DEMO:
        new = fetch_movers()
        for k, v in new.items():
            if k in saved:
                saved[k]["why"] = sorted(set(saved[k]["why"]) | set(v["why"]))
                if v.get("pct") is not None:
                    saved[k]["pct"] = v["pct"]
            else:
                saved[k] = v
        if new:
            try:
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(saved))
                tmp.replace(path)
            except OSError:
                pass
            for old in MOVERS_DIR.glob("movers_*.json"):     # keep a week
                if old.name < f"movers_{(today - timedelta(days=7)).isoformat()}.json":
                    try:
                        old.unlink()
                    except OSError:
                        pass
    if DEMO:
        saved = {s: {"symbol": s, "why": [w], "pct": p} for s, w, p in
                 (("CVNA", "top gainer", 8.4), ("ENPH", "top loser", -6.1), ("SNAP", "top volume", 3.2),
                  ("DECK", "top gainer", 5.0), ("F", "top volume", 1.1))}
    return saved


def run_swing_scan():
    settings = opp_settings()
    path, syms = opp_watchlist()
    OPP["watchlist"] = {"file": path.name if path else None, "count": len(syms)}
    if DEMO:
        syms = syms[:40]
    movers = {}
    if settings.get("movers"):
        today_ = date(2026, 11, 25) if DEMO else et_now().date()
        phase_ = session_phase()[0]
        try:
            # during / right after the session: fetch fresh; otherwise use what was collected today
            movers = day_movers(today_, refresh=phase_ in ("open", "mid", "last") or session_over_today())
        except Exception as e:  # noqa: BLE001
            print("[opps] movers:", e)
        extra = [m for m in sorted(movers, key=lambda k: -abs(movers[k].get("pct") or 0)) if m not in syms][:MOVERS_MAX]
        for m in movers:
            movers[m] = {**movers[m], "added": m in extra}     # added = not on your watchlist
        syms = syms + extra
    OPP["moversAdded"] = [m for m in movers if m in syms]
    today = date(2026, 11, 25) if DEMO else et_now().date()
    over = False if DEMO else session_over_today()
    try:
        spy = demo_daily("SPY") if DEMO else daily_bars("SPY")
        mkt = opp.market_trend(opp.completed_bars(spy, today, over))
    except Exception as e:  # noqa: BLE001
        mkt = {"trend": "unknown", "error": str(e)[:120]}
    quotes = {} if DEMO else live_quotes(syms)
    cands, skipped = [], []
    for i, sym in enumerate(syms):
        OPP["progress"] = f"swing scan {i + 1}/{len(syms)}: {sym}"
        try:
            bars = demo_daily(sym) if DEMO else daily_bars(sym)
        except Exception as e:  # noqa: BLE001
            skipped.append({"symbol": sym, "reason": "no price history: " + friendly_error(e)[:80]})
            continue
        cb = opp.completed_bars(bars, today, over)
        ok, why = opp.liquid(cb)
        if not ok:
            skipped.append({"symbol": sym, "reason": why})
            continue
        bt = _backtest_cached(sym, cb)
        I = opp.indicators(cb)
        last = len(cb) - 1
        sigs = opp.signals_at(I, last)
        rel_vol = float(I.v[last] / I.vavg20[last]) if I.vavg20[last] == I.vavg20[last] and I.vavg20[last] > 0 else None
        for setup, side in sigs:
            cands.append({"symbol": sym, "setup": setup, "side": side, "atr": float(I.atr14[last]),
                          "close": float(I.c[last]), "signalTime": cb[last]["time"], "relVol": rel_vol,
                          "stats": bt.get((setup, side)), "conf": sum(1 for s in sigs if s[1] == side)})
    items = []
    for j, cd in enumerate(cands):
        sym = cd["symbol"]
        OPP["progress"] = f"pricing contracts {j + 1}/{len(cands)}: {sym}"
        sm, tm, hold = opp.SETUPS[cd["setup"]]
        price = quotes.get(sym) or cd["close"]
        if DEMO:
            price = round(cd["close"] * (1 + 0.002 * (1 if cd["side"] == "long" else -1)), 2)
        a = cd["atr"]
        long_ = cd["side"] == "long"
        moved = (price - cd["close"]) * (1 if long_ else -1)
        why = opp.SETUP_WHY.get((cd["setup"], cd["side"]), "")
        base = {"symbol": sym, "setup": cd["setup"], "side": cd["side"], "dir": "CALL" if long_ else "PUT",
                "type": "swing", "why": why, "record": cd["stats"], "hold": hold, "signalTime": cd["signalTime"]}
        if sym in movers:
            base["mover"] = movers[sym]
        if moved > 0.6 * a:
            items.append({**base, "reason": f"entry missed: already moved {moved / a:.1f} ATR since the signal"})
            continue
        if moved < -sm * a:
            items.append({**base, "reason": "already through the stop since the signal"})
            continue
        stop_u = price - sm * a if long_ else price + sm * a
        t2_u = price + tm * a if long_ else price - tm * a
        t1_u = price + 0.5 * tm * a if long_ else price - 0.5 * tm * a
        try:
            chain = demo_chain(sym, price, 0.22 + (sum(map(ord, sym)) % 30) / 100) if DEMO else _contract_chain(sym, 50)
            it = build_trade(sym, cd["setup"], cd["side"], "swing", price, stop_u, t1_u, t2_u, hold, chain, cd["stats"], mkt,
                             cd["relVol"], cd["conf"], why, settings, now=DEMO_NOW if DEMO else None)
        except Exception as e:  # noqa: BLE001
            it = {**base, "reason": "option chain unavailable: " + friendly_error(e)[:100]}
        it["signalTime"] = cd["signalTime"]
        if sym in movers:
            it["mover"] = movers[sym]
        it["id"] = f"{sym}|{cd['setup']}|{cd['side']}|{datetime.fromtimestamp(cd['signalTime'], timezone.utc).date().isoformat()}"
        items.append(it)
    log_picks(items)
    record = resolve_picks(today, over)
    return {"items": items, "skipped": skipped, "market": mkt, "scanned": len(syms), "candidates": len(cands),
            "movers": sum(1 for m in movers.values() if m.get("added")),
            "record": record, "asOf": datetime.now().strftime("%H:%M:%S"),
            "signalDay": (datetime.fromtimestamp(cands[0]["signalTime"], timezone.utc).date().isoformat() if cands else None)}


def run_day_scan():
    """Intraday GEX setups (the dashboard's live setups) on the liquid names of the watchlist."""
    settings = opp_settings()
    _, syms = opp_watchlist()
    liq = [s for s in DAY_LIQUID if s in syms][:DAY_MAX] or ["QQQ", "SPY"]
    if DEMO:
        liq = ["QQQ"]
    phase, mins, today = session_phase()
    items = []
    if phase not in ("open", "mid", "last"):
        return {"items": [], "note": "Day trades are scanned during market hours.", "symbols": liq, "asOf": datetime.now().strftime("%H:%M:%S")}
    mkt = (OPP.get("result") or {}).get("swing", {}).get("market") or {}
    for i, sym in enumerate(liq):
        OPP["progress"] = f"day-trade scan {i + 1}/{len(liq)}: {sym}"
        try:
            r = cached_build(sym, 7, tf="5m", subscribe=False)
            now_ts = time.time()
            bars = [b for b in (r.get("candles") or []) if not b.get("ext") and (DEMO or b["time"] + 300 <= now_ts)]
            stats = level_stats(sym, 7)
            sb = pln.session_bars(bars, today)
            zones = pln.build_zones(r, pln.vwap_of(sb) if sb else None, stats, phase, today)
            found = pln.detect_setups(r, bars, zones, phase, today)
            setups = TRACKER.update(sym, today, found, bars)
            if not DEMO:
                try:
                    log_live_setups(sym, 7, setups, phase, vol_now(sym, r))
                except Exception:  # noqa: BLE001
                    pass
            live = [s for s in setups if s["status"] == "active" and (DEMO or now_ts - (s["time"] + 300) <= 20 * 60)]
            if not live:
                continue
            chain = json.loads(DEMO_PATH.read_text()) if DEMO else fetch_chain(sym, 7, strike_count_for(sym))
            if DEMO:
                chain = trd.demo_prices(chain, DEMO_NOW)
            price = r["spot"]
            for s in live:
                long_ = s["side"] == "long"
                risk = abs(s["entry"] - s["stop"])
                if (price - s["stop"]) * (1 if long_ else -1) <= 0 or (s["target"] - price) * (1 if long_ else -1) <= 0.5 * risk:
                    continue   # already stopped, or most of the move is gone
                b = edge_badge(sym, 7, f"{s['kind']}|{s['side']}", "pos" if r["regime"] == "positive" else "neg") or {}
                st = {"n": b.get("n") or 0, "win": b.get("win"), "exp": b.get("exp"), "scope": b.get("scope")}
                stop_u = price - risk if long_ else price + risk
                t2_u = s["target"]
                t1_u = price + 0.5 * (t2_u - price)
                it = build_trade(sym, s["kind"], s["side"], "day", price, stop_u, t1_u, t2_u, 1, chain, st, mkt, None, 1,
                                 s.get("why") or "", settings, now=DEMO_NOW if DEMO else None)
                it["id"] = f"{sym}|{s['kind']}|{s['side']}|{today}|{s['time']}"
                it["level"] = s.get("level")
                items.append(it)
        except Exception as e:  # noqa: BLE001
            print(f"[opps] day scan {sym}: {type(e).__name__}: {e}")
    return {"items": items, "symbols": liq, "asOf": datetime.now().strftime("%H:%M:%S")}


# ---- the scanner's own record (swing picks, resolved with the same rules as the backtest)
def _read_log():
    try:
        return json.loads(OPP_LOG.read_text())
    except (OSError, ValueError):
        return []


def log_picks(items):
    q = [x for x in items if x.get("qualified") and x.get("id")]
    if not q:
        return
    with _opp_log_lock:
        log = _read_log()
        have = {x["id"] for x in log}
        for x in q:
            if x["id"] in have:
                continue
            log.append({"id": x["id"], "symbol": x["symbol"], "setup": x["setup"], "side": x["side"],
                        "signalTime": x["signalTime"], "prob": x.get("prob"), "plan": x.get("plan"),
                        "contract": (x.get("contract") or {}).get("symbol"), "first": int(time.time()), "R": None})
        log = log[-3000:]
        tmp = OPP_LOG.with_suffix(".tmp")
        tmp.write_text(json.dumps(log))
        tmp.replace(OPP_LOG)


def resolve_picks(today, over):
    with _opp_log_lock:
        log = _read_log()
    changed = False
    for x in log:
        if x.get("R") is not None:
            continue
        try:
            bars = demo_daily(x["symbol"]) if DEMO else daily_bars(x["symbol"])
        except Exception:  # noqa: BLE001
            continue
        cb = opp.completed_bars(bars, today, over)
        idx = next((k for k, b in enumerate(cb) if b["time"] == x["signalTime"]), None)
        if idx is None:
            continue
        res = opp.simulate(opp.indicators(cb), idx, x["side"], x["setup"])
        if res:
            x["R"], _, x["how"] = round(float(res[0]), 3), res[1], res[2]
            changed = True
    if changed:
        with _opp_log_lock:
            tmp = OPP_LOG.with_suffix(".tmp")
            tmp.write_text(json.dumps(log))
            tmp.replace(OPP_LOG)
    done = [x["R"] for x in log if x.get("R") is not None]
    s = opp.stats(done)
    s["open"] = sum(1 for x in log if x.get("R") is None)
    return s


def opp_run(kinds):
    """Run the requested scans (one at a time)."""
    if not _opp_lock.acquire(blocking=False):
        return
    try:
        OPP["state"] = "running"
        res = dict(OPP.get("result") or {})
        if "swing" in kinds:
            res["swing"] = run_swing_scan()
            OPP["lastSwing"] = time.time()
        if "day" in kinds:
            res["day"] = run_day_scan()
            OPP["lastDay"] = time.time()
        OPP["result"] = res
        OPP["error"] = None
        try:
            tmp = OPP_LATEST.with_suffix(".tmp")
            tmp.write_text(json.dumps({"saved": time.time(), "result": res}))
            tmp.replace(OPP_LATEST)
        except OSError:
            pass
    except Exception as e:  # noqa: BLE001
        OPP["error"] = friendly_error(e)
        print("[opps] scan failed:", OPP["error"])
    finally:
        OPP["state"] = "idle"
        OPP["progress"] = ""
        _opp_lock.release()


class OppScanner(threading.Thread):
    """Swing scan at start, at 9:45 ET, hourly during the session and after the close; day-trade scan every
    5 minutes during the session. A manual "Scan now" runs at once."""

    def __init__(self):
        super().__init__(daemon=True)

    def due(self):
        kinds = set(OPP["force"])
        OPP["force"] = set()
        now = time.time()
        et = et_now()
        phase = session_phase()[0]
        ls, ld = OPP["lastSwing"], OPP["lastDay"]
        if ls is None:
            kinds.add("swing")
        else:
            last_et = datetime.fromtimestamp(ls, cdl.ET) if cdl.ET else datetime.fromtimestamp(ls)
            if last_et.date() != et.date():
                kinds.add("swing")
            elif phase in ("open", "mid", "last") and et.hour * 60 + et.minute >= 585 and \
                    (585 > last_et.hour * 60 + last_et.minute or now - ls >= 3600):   # 9:45 ET, then hourly
                kinds.add("swing")
            elif phase == "closed" and session_over_today() and last_et.hour * 60 + last_et.minute < 16 * 60 + 10 \
                    and et.hour * 60 + et.minute >= 16 * 60 + 10:
                kinds.add("swing")
        if opp_settings()["dayScan"] and phase in ("open", "mid", "last") and (ld is None or now - ld >= 300):
            kinds.add("day")
        return kinds

    def run(self):
        try:
            saved = json.loads(OPP_LATEST.read_text())
            if time.time() - saved.get("saved", 0) < 12 * 3600:
                OPP["result"] = saved.get("result")
        except (OSError, ValueError):
            pass
        time.sleep(3)
        while True:
            try:
                k = self.due()
                if k:
                    opp_run(k)
            except Exception as e:  # noqa: BLE001
                print("[opps] scheduler:", e)
            time.sleep(15)


opp_scanner = None


def watchlist_info():
    path, syms = opp_watchlist()
    return {"file": path.name if path else None, "count": len(syms)}


def opp_view():
    s = opp_settings()
    res = OPP.get("result") or {}
    sw, dy = res.get("swing") or {}, res.get("day") or {}
    items = [qualify(dict(x), s) for x in (sw.get("items") or []) + (dy.get("items") or [])]
    allq = [x for x in items if x.get("qualified")]
    allq.sort(key=lambda x: -(x.get("score") or -9))
    top = allq[:s["maxTop"]]
    more = allq[s["maxTop"]:]
    watching = [x for x in items if not x.get("qualified")]
    watching.sort(key=lambda x: (-(x.get("prob") or 0), x["symbol"]))
    return {"top": top, "more": more, "watching": watching[:80], "settings": s, "market": sw.get("market"),
            "skipped": sw.get("skipped", []), "scanned": sw.get("scanned"), "candidates": sw.get("candidates"),
            "signalDay": sw.get("signalDay"), "record": sw.get("record"), "daySymbols": dy.get("symbols"),
            "movers": sw.get("movers"),
            "dayNote": dy.get("note"), "swingAsOf": sw.get("asOf"), "dayAsOf": dy.get("asOf"),
            "state": OPP["state"], "progress": OPP["progress"], "error": OPP["error"], "watchlist": watchlist_info(),
            "demo": DEMO, "updated": datetime.now().strftime("%H:%M:%S")}


@app.route("/api/opps", methods=["GET"])
def api_opps():
    return jsonify(opp_view())


@app.route("/api/opps/scan", methods=["POST"])
def api_opps_scan():
    body = request.get_json(silent=True) or {}
    kinds = {k for k in (body.get("kinds") or ["swing", "day"]) if k in ("swing", "day")}
    if opp_scanner is None:   # e.g. tests: run inline
        opp_run(kinds)
    else:
        OPP["force"] |= kinds
    return jsonify(opp_view())


@app.route("/api/opps/watchlist", methods=["POST"])
def api_opps_watchlist():
    """Save a watchlist sent from the page (the thinkorswim .csv export) as watchlist.csv in this folder."""
    body = request.get_json(silent=True) or {}
    text = str(body.get("text") or "")[:500_000]
    syms = opp.parse_watchlist(text)
    if not syms:
        return jsonify({"error": "No symbols found in that file. Use thinkorswim's watchlist menu -> Export to file (.csv)."}), 400
    path = HERE / "watchlist.csv"
    path.write_text("Symbol\n" + "\n".join(syms) + "\n", encoding="utf-8")
    OPP["watchlist"] = {"file": path.name, "count": len(syms)}
    if opp_scanner is not None:
        OPP["force"] |= {"swing"}
    return jsonify({**opp_view(), "saved": len(syms)})


@app.route("/api/opps/settings", methods=["POST"])
def api_opps_settings():
    s = opp_save_settings(request.get_json(silent=True) or {})
    return jsonify({**opp_view(), "settings": s})


def main():
    global client, DEMO, SOURCE, streamer, opp_scanner
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="use saved sample data, no Schwab login")
    ap.add_argument("--port", type=int, default=8050)
    ap.add_argument("--phone", action="store_true", help="let your phone open the dashboard (home Wi-Fi or Tailscale), with an access code")
    args = ap.parse_args()
    if args.phone:
        PHONE.enable(args.port)
    DEMO = args.demo
    if CONFIG_PATH.exists():
        SOURCE = data_source(json.loads(CONFIG_PATH.read_text()))
    if not DEMO:
        client = make_client()
        cfg = json.loads(CONFIG_PATH.read_text())
        global FLOW_PER_SIDE, FLOW_EXPS
        FLOW_PER_SIDE = int(cfg.get("flow_strikes_each_side", FLOW_PER_SIDE))
        FLOW_EXPS = int(cfg.get("flow_expirations", FLOW_EXPS))
        # the live stream is Schwab-only; with tastytrade the page refreshes on its normal 15-30s poll
        if cfg.get("streaming", True) and SOURCE == "schwab":  # needs the Accounts and Trading product on the Schwab app
            streamer = Streamer()
            streamer.start()
    else:
        streamer = DemoStreamer(636.57, int(datetime(2026, 11, 25, 14, 30, tzinfo=timezone.utc).timestamp()) + 389 * 60)
        streamer.start()
    opp_scanner = OppScanner()
    opp_scanner.start()
    url = f"http://127.0.0.1:{args.port}"
    print(f"GEX dashboard running at {url}  (Ctrl+C to stop)")
    if PHONE.enabled:
        print(PHONE.banner())
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    app.run(host="0.0.0.0" if PHONE.enabled else "127.0.0.1", port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
