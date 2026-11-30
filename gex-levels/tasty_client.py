"""Tastytrade data source with the same calls and JSON shapes as schwab-py's client,
so server.py, candles.py and accounts.py work unchanged.

Option chains come from the tastytrade nested chain (REST) plus DXLink events
(Greeks, Quote, Summary for open interest, Trade for volume). One DXLink
connection runs in a background thread; subscriptions stay open, so after the
first request for a symbol its numbers are live. Read-only: nothing here can
place, change or cancel orders.
"""
from __future__ import annotations

import asyncio
import math
import threading
import time
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from tastytrade import Account, DXLinkStreamer, Session
from tastytrade.dxfeed import Candle, Greeks, Quote, Summary, Trade
from tastytrade.instruments import Future, NestedOptionChain, Option

ET = ZoneInfo("America/New_York")
EVENTS = (Greeks, Quote, Summary, Trade, Candle)
BATCH = 500   # DXLink rejects a subscribe message over 64 KB (~1500 symbols)
# DXLink drops the connection ("subscription rate is too high") past a ~8k burst then ~180 subs/s (measured Nov 2026)
RATE, BURST = 120.0, 6000.0
NEAR_EXPS = 10   # quotes/trades only for the nearest expirations (the Trade view shows 10); greeks + OI for all


def _f(x):
    """Decimal/None/NaN -> float or None."""
    if x is None:
        return None
    v = float(x)
    return v if math.isfinite(v) else None


class _Resp:
    """Stands in for the httpx response schwab-py returns."""

    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


class TastyClient:
    def __init__(self, client_secret: str, refresh_token: str):
        self.session = Session(client_secret, refresh_token)
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.st = None
        self.ready = threading.Event()
        self.data = {c.__name__: {} for c in EVENTS}     # event type -> streamer symbol -> latest event
        self.subs = {c.__name__: set() for c in EVENTS if c is not Candle}
        self.candle_last: dict = {}                       # candle symbol -> when its last event arrived
        self._chains: dict = {}
        self._futs: dict = {}                            # '/ES' -> (when, front-month streamer symbol)
        self.tokens, self.t_tok = BURST, time.monotonic()
        self.lock = asyncio.Lock()
        self._call(self._probe())                         # fail fast on bad credentials
        asyncio.run_coroutine_threadsafe(self._stream_forever(), self.loop)
        if not self.ready.wait(20):
            raise RuntimeError("Could not connect to the tastytrade streamer (DXLink)")

    # ------------------------------------------------------------ plumbing
    def _call(self, coro, timeout=60):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    async def _probe(self):
        await self.session.refresh()

    async def _stream_forever(self):
        while True:
            try:
                async with DXLinkStreamer(self.session) as st:
                    tasks = [asyncio.create_task(self._pump(st, c)) for c in EVENTS]
                    self.st = st
                    # resubscribe after a reconnect (in the background, through the throttle)
                    jobs = []
                    for c in EVENTS:
                        syms = sorted(self.subs.get(c.__name__, ()))
                        jobs += [(c, syms[i:i + BATCH]) for i in range(0, len(syms), BATCH)]
                    asyncio.create_task(self._subscribe(st, jobs))
                    self.ready.set()
                    await asyncio.gather(*tasks)
            except Exception as e:  # noqa: BLE001 - keep the dashboard alive; reconnect
                while isinstance(e, BaseExceptionGroup) and len(e.exceptions) == 1:
                    e = e.exceptions[0]   # anyio wraps the real error in task groups
                print("tastytrade stream dropped, reconnecting:", type(e).__name__, str(e)[:200])
            self.st = None
            await asyncio.sleep(5)

    async def _pump(self, st, cls):
        store = self.data[cls.__name__]
        async for ev in st.listen(cls):
            if cls is Candle:
                store.setdefault(ev.event_symbol, {})[ev.time] = ev
                self.candle_last[ev.event_symbol] = time.time()
            else:
                store[ev.event_symbol] = ev

    async def _subscribe(self, st, jobs):
        """jobs: [(event class, symbols <= BATCH)], sent in order under the DXLink rate limit.
        The lock is taken per batch, so a small request (a new symbol) slips in between a big chain's batches."""
        for cls, syms in jobs:
            async with self.lock:
                now = time.monotonic()
                self.tokens = min(BURST, self.tokens + (now - self.t_tok) * RATE)
                self.t_tok = now
                if self.tokens < len(syms):
                    await asyncio.sleep((len(syms) - self.tokens) / RATE)
                    self.tokens = len(syms)
                    self.t_tok = time.monotonic()
                self.tokens -= len(syms)
                await st.subscribe(cls, syms)

    def _want(self, classes, syms):
        """Subscribe what isn't yet, in symbol order (nearest expirations first); returns at once."""
        if not self.ready.wait(20) or self.st is None:
            raise RuntimeError("tastytrade streamer is reconnecting")
        jobs = []
        for i in range(0, len(syms), BATCH):
            for cls in classes:
                have = self.subs[cls.__name__]
                new = [s for s in syms[i:i + BATCH] if s not in have]
                have.update(new)
                if new:
                    jobs.append((cls, new))
        return asyncio.run_coroutine_threadsafe(self._subscribe(self.st, jobs), self.loop) if jobs else None

    def _wait(self, classes, syms, timeout, sent=None):
        """Wait until every symbol has data, or nothing new has arrived for 1.5s after this request's
        subscriptions (`sent`, from _want) went out (some far strikes never send events), or the timeout."""
        end, last, still = time.time() + timeout, -1, time.time()
        while time.time() < end:
            have = sum(s in self.data[c.__name__] for c in classes for s in syms)
            if have == len(classes) * len(syms):
                return
            if have != last:
                last, still = have, time.time()
            elif time.time() - still > 1.5 and (sent is None or sent.done()):
                return
            time.sleep(0.2)

    def _ensure(self, classes, syms, timeout=12.0):
        self._wait(classes, syms, timeout, self._want(classes, syms))

    def _ev(self, cls, sym):
        return self.data[cls.__name__].get(sym)

    def _quote(self, sym):
        """(bid, ask, mid) from the latest Quote."""
        q = self._ev(Quote, sym)
        bid, ask = (_f(q.bid_price), _f(q.ask_price)) if q else (None, None)
        mid = (bid + ask) / 2 if bid and ask else None
        return bid or 0.0, ask or 0.0, mid

    # ------------------------------------------------------------ option chain
    def _nested(self, sym):
        hit = self._chains.get(sym)
        if not hit or time.time() - hit[0] > 3600:
            hit = (time.time(), self._call(NestedOptionChain.get(self.session, sym)))
            self._chains[sym] = hit
        return hit[1]

    def _spot(self, sym):
        self._wait((Trade, Summary), [sym], 8, self._want((Trade, Summary, Quote), [sym]))   # indexes (SPX) never send a Quote
        t, s = self._ev(Trade, sym), self._ev(Summary, sym)
        mid = self._quote(sym)[2]
        spot = _f(t.price) if t else None
        spot = spot or mid or (_f(s.day_close_price) if s else None) or (_f(s.prev_day_close_price) if s else None)
        if not spot:
            raise RuntimeError(f"tastytrade has no price for {sym}")
        und = {"last": spot, "mark": mid or spot,
               "close": _f(s.prev_day_close_price) if s else None,
               "highPrice": _f(s.day_high_price) if s else None,
               "lowPrice": _f(s.day_low_price) if s else None}
        return spot, und

    def get_option_chain(self, symbol, contract_type=None, strike_count=80, include_underlying_quote=True,
                         from_date=None, to_date=None, **_):
        sym = symbol.lstrip("$")
        spot, und = self._spot(sym)
        exps = sorted(((ch, e) for ch in self._nested(sym) for e in ch.expirations
                       if not (from_date and e.expiration_date < from_date)
                       and not (to_date and e.expiration_date > to_date)),
                      key=lambda x: x[1].expiration_date)
        near_dates = sorted({e.expiration_date for _, e in exps})[:NEAR_EXPS]
        picked = []   # (chain, expiration, strike), nearest expiration first
        for ch, e in exps:
            # shortcut: strike_count = total strikes nearest the money (Schwab's is per side); ~±7% for SPX at 200
            picked += [(ch, e, k) for k in sorted(e.strikes, key=lambda k: abs(float(k.strike_price) - spot))[:strike_count]]
        both = lambda rows: [s for _, _, k in rows for s in (k.call_streamer_symbol, k.put_streamer_symbol)]
        near = both([p for p in picked if p[1].expiration_date in near_dates])
        allsyms = both(picked)
        self._want((Greeks, Summary, Quote, Trade), near)
        self._wait((Greeks, Summary), allsyms, 25, self._want((Greeks, Summary), allsyms))

        maps = {"CALL": {}, "PUT": {}}
        for ch, e, k in picked:
            settle = dtime(9, 30) if e.settlement_type == "AM" else dtime(16, 0)
            exp_iso = datetime.combine(e.expiration_date, settle, ET).astimezone(timezone.utc).isoformat()
            for pc, occ, ss in (("CALL", k.call, k.call_streamer_symbol), ("PUT", k.put, k.put_streamer_symbol)):
                g, s, t = self._ev(Greeks, ss), self._ev(Summary, ss), self._ev(Trade, ss)
                bid, ask, mid = self._quote(ss)
                iv = _f(g.volatility) if g else None
                c = {
                    "putCall": pc, "symbol": occ, "strikePrice": float(k.strike_price),
                    "expirationDate": exp_iso, "daysToExpiration": e.days_to_expiration,
                    "bid": bid, "ask": ask, "mark": mid if mid is not None else (_f(g.price) if g else None),
                    "last": _f(t.price) if t else None,
                    "volatility": iv * 100 if iv is not None else None,
                    "delta": _f(g.delta) if g else None, "gamma": _f(g.gamma) if g else None,
                    "theta": _f(g.theta) if g else None, "vega": _f(g.vega) if g else None,
                    "openInterest": int(s.open_interest or 0) if s else 0,
                    "totalVolume": int(_f(t.day_volume) or 0) if t else 0,
                    "multiplier": ch.shares_per_contract,
                    "nonStandard": ch.option_chain_type != "Standard",
                }
                key = f"{e.expiration_date.isoformat()}:{e.days_to_expiration}"
                maps[pc].setdefault(key, {}).setdefault(f"{float(k.strike_price):.1f}", []).append(c)
        return _Resp({"symbol": sym, "underlyingPrice": spot, "underlying": und,
                      "callExpDateMap": maps["CALL"], "putExpDateMap": maps["PUT"]})

    # ------------------------------------------------------------ price history
    def _candles(self, symbol, interval, start_datetime=None, end_datetime=None, need_extended_hours_data=False):
        sym = symbol.lstrip("$")
        if interval == "1d":   # daily bars get no data with the trading-hours-only flag
            need_extended_hours_data = True
        dx = interval[1:] if interval in ("1m", "1h", "1d") else interval   # DXLink echoes 1d back as d, 1m as m
        key = f"{sym}{{={dx}}}" if need_extended_hours_data else f"{sym}{{={dx},tho=true}}"
        if not self.ready.wait(20) or self.st is None:
            raise RuntimeError("tastytrade streamer is reconnecting")
        self.data["Candle"].pop(key, None)
        self.candle_last.pop(key, None)
        start = start_datetime.astimezone(timezone.utc) if start_datetime else None
        self._call(self.st.subscribe_candle([sym], interval, start, need_extended_hours_data))
        t0 = time.time()
        while time.time() - t0 < 15:   # the history arrives as one burst: wait for it to go quiet
            last = self.candle_last.get(key)
            if last and time.time() - last > 1.0:
                break
            time.sleep(0.2)
        end_ms = end_datetime.timestamp() * 1000 if end_datetime else math.inf
        # dxfeed stamps daily candles at midnight UTC (the evening before in ET); Schwab uses the trading day
        shift = 12 * 3600 * 1000 if interval == "1d" else 0
        out = []
        for ts, c in sorted((self.data["Candle"].get(key) or {}).items()):
            o, h, l, cl = (_f(c.open), _f(c.high), _f(c.low), _f(c.close))
            if not (o and h and l and cl) or ts > end_ms:
                continue
            out.append({"datetime": ts + shift, "open": o, "high": h, "low": l, "close": cl,
                        "volume": _f(c.volume) or 0})
        return _Resp({"symbol": symbol, "candles": out, "empty": not out})

    def get_price_history_every_minute(self, symbol, **kw):
        return self._candles(symbol, "1m", **kw)

    def get_price_history_every_five_minutes(self, symbol, **kw):
        return self._candles(symbol, "5m", **kw)

    def get_price_history_every_fifteen_minutes(self, symbol, **kw):
        return self._candles(symbol, "15m", **kw)

    def get_price_history_every_thirty_minutes(self, symbol, **kw):
        return self._candles(symbol, "30m", **kw)

    def get_price_history_every_day(self, symbol, **kw):
        return self._candles(symbol, "1d", **kw)

    def get_market_hours(self, *a, **kw):
        # shortcut: no market-hours lookup, so server.py assumes 9:30-16:00 ET (no half days/holidays); add via get_market_sessions if needed
        raise NotImplementedError("market hours not wired up for tastytrade")

    # ------------------------------------------------------------ accounts (read-only)
    async def _accounts(self):
        out = []
        for a in await Account.get(self.session):
            bal = await a.get_balances(self.session)
            pos = await a.get_positions(self.session, include_marks=True)
            out.append((a, bal, pos))
        return out

    def get_accounts(self, fields=None):
        res = []
        for a, bal, pos in self._call(self._accounts()):
            rows = []
            for p in pos:
                typ = {"Equity Option": "OPTION", "Equity": "EQUITY"}.get(p.instrument_type.value)
                if typ is None:   # shortcut: futures/crypto positions skipped; accounts.py only models stocks and options
                    continue
                qty, mult = float(p.quantity), float(p.multiplier or 1)
                sign = -1 if p.quantity_direction == "Short" else 1
                mark = _f(p.mark_price)
                avg, close = float(p.average_open_price), _f(p.close_price)
                val = (mark or 0) * qty * mult * sign
                rows.append({
                    "instrument": {"assetType": typ, "symbol": p.symbol, "underlyingSymbol": p.underlying_symbol},
                    "longQuantity": qty if sign > 0 else 0, "shortQuantity": qty if sign < 0 else 0,
                    "averagePrice": avg, "marketValue": val,
                    "currentDayProfitLoss": (mark - close) * qty * mult * sign if mark and close else 0,
                    "longOpenProfitLoss": (mark - avg) * qty * mult * sign if mark is not None else 0,
                })
            res.append({"securitiesAccount": {
                "accountNumber": a.account_number, "type": a.margin_or_cash,
                "currentBalances": {"liquidationValue": _f(bal.net_liquidating_value),
                                    "cashBalance": _f(bal.cash_balance),
                                    "buyingPower": _f(bal.derivative_buying_power)},
                "positions": rows}})
        return _Resp(res)

    def _future(self, root):
        """'/ES' -> the front-month streamer symbol (e.g. '/ESZ26:XCME'), looked up once a day."""
        hit = self._futs.get(root)
        if not hit or time.time() - hit[0] > 86400:
            futs = self._call(Future.get(self.session, product_codes=[root.lstrip("/")]))
            futs = futs if isinstance(futs, list) else [futs]
            front = next((f for f in futs if f.active_month), None) or min(futs, key=lambda f: f.expiration_date)
            hit = self._futs[root] = (time.time(), front.streamer_symbol)
        return hit[1]

    def _und_symbol(self, s):
        if len(s) >= 21:
            return Option.occ_to_streamer_symbol(s)
        return self._future(s) if s.startswith("/") else s.lstrip("$")

    # ------------------------------------------------------------ journal (read-only)
    def get_account_numbers(self):
        accts = self._call(Account.get(self.session))
        return _Resp([{"accountNumber": a.account_number, "hashValue": a.account_number} for a in accts])

    def get_transactions(self, account_hash, start_date=None, end_date=None, **_):
        """tastytrade Trade history in schwab-py's transaction shape (one leg per transaction)."""
        async def run():
            acct = await Account.get(self.session, account_hash)
            return await acct.get_history(self.session, type="Trade", page_offset=None,
                                          start_date=start_date.date() if start_date else None,
                                          end_date=end_date.date() if end_date else None)
        out = []
        for t in self._call(run(), timeout=120):
            typ = {"Equity Option": "OPTION", "Equity": "EQUITY"}.get(getattr(t.instrument_type, "value", None))
            if typ is None or not t.quantity or not t.price:
                continue   # shortcut: futures/crypto fills skipped; journal.py only models stocks and options
            action = str(getattr(t.action, "value", t.action) or "")
            qty = float(t.quantity)
            fees = sum(abs(float(x)) for x in (t.commission, t.clearing_fees, t.regulatory_fees,
                                                t.proprietary_index_option_fees) if x)
            out.append({
                "type": "TRADE", "status": "VALID", "time": t.executed_at.isoformat(),
                "activityId": t.id, "orderId": t.order_id,
                "transferItems": [
                    {"instrument": {"assetType": typ, "symbol": t.symbol, "underlyingSymbol": t.underlying_symbol},
                     "amount": qty if action.startswith("Buy") else -qty,
                     "cost": float(t.value),   # the SDK signs it: debit (buy) < 0
                     "price": float(t.price),
                     "positionEffect": "OPENING" if "Open" in action else "CLOSING"},
                    {"feeType": "COMMISSION", "cost": -fees},
                ]})
        return _Resp(out)

    def get_quotes(self, symbols, **_):
        conv = {s: self._und_symbol(s) for s in symbols}
        opts = [v for k, v in conv.items() if len(k) >= 21]
        unds = [v for k, v in conv.items() if len(k) < 21]
        if opts:
            self._ensure((Greeks, Quote), opts, timeout=8)
        if unds:
            self._wait((Trade,), unds, 8, self._want((Quote, Trade), unds))
        out = {}
        for orig, ss in conv.items():
            g, t = self._ev(Greeks, ss), self._ev(Trade, ss)
            mid = self._quote(ss)[2]
            q = {"mark": mid, "lastPrice": _f(t.price) if t else None}
            if g:
                iv = _f(g.volatility)
                q.update({"delta": _f(g.delta), "gamma": _f(g.gamma), "theta": _f(g.theta), "vega": _f(g.vega),
                          "volatility": iv * 100 if iv is not None else None})
            out[orig] = {"quote": q}
        return _Resp(out)
