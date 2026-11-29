# GEX Levels - User Guide

## What it does

- Every 30 seconds it pulls the full option chain from Schwab (the same data
  thinkorswim uses), computes dealer gamma exposure (GEX) for every expiration
  you pick, and shows it in your browser at http://127.0.0.1:8050
- Chart: 1-minute candles with the top GEX levels (purple = negative gamma,
  cyan = positive gamma), Put Wall, Call Wall, yellow dashed GEX Flip, and
  PDH/PDL. The right panel shows net GEX by strike, lined up with the price axis.
  Flame icons mark strikes where today's volume is more than 2x open interest.
- Open interest comes in automatically every morning. You never type it in.
- It runs outside thinkorswim, so it does not slow your charts down.

## STEP 1 - Install Python (one time)

- Install Python 3.11 or newer from python.org (Windows installer).
- On the first installer screen, tick "Add python.exe to PATH".

## STEP 2 - Try the demo (no login needed)

- Download this repository (Code > Download ZIP, then unzip) or `git clone` it anywhere
- Double-click  start-demo.bat
  The first run installs the packages (about a minute), then your browser opens
  with the 11/25 QQQ data.

## STEP 3 - Create your Schwab developer app (one time, approval can take 1-3 days)

1. Go to developer.schwab.com and register (use your normal email).
2. Dashboard -> Apps -> Create App:
   - API Product: Market Data Production (add Accounts and Trading too if offered)
   - Callback URL: `https://127.0.0.1:8182` (type exactly this)
   - App name: anything, e.g. GEX Levels
3. Wait until the app status says "Ready For Use".
4. Open the app and copy the App Key and the Secret.

## STEP 4 - Connect it

1. In this folder, copy config.example.json and rename the copy to config.json
2. Open config.json in Notepad and paste your App Key and Secret between the
   quotes. Save.
3. Double-click  start.bat
4. A Schwab login page opens. Log in with your Schwab brokerage login and approve.
5. The browser then shows a security warning for https://127.0.0.1:8182. This is
   expected (the program catches the login on your own PC). Click
   Advanced -> Continue. The window says you can close it.
6. The dashboard opens at http://127.0.0.1:8050

About once a week Schwab makes you log in again. start.bat opens the login page
for you when that happens. If the dashboard is already running when the login
expires (or Schwab ends it early, e.g. "InvalidTokenError: token_invalid"), it
opens the Schwab login page in your browser by itself: log in, approve, click
Advanced -> Continue on the 127.0.0.1 warning, and it reconnects without a
restart. About 12 hours before the 7 days are up, a banner offers "Log in now"
so it never expires in the middle of the session. If you close the login page
without finishing, use the banner's button (it won't reopen by itself for 30
minutes).

## Use it on your phone (iPhone or Android)

- The dashboard keeps running on your PC; the phone opens it in its browser.
  Nothing is installed on the phone, and it stays read-only.
- At home (same Wi-Fi):
  1. Close the dashboard window, then double-click start-phone.bat instead of
     start.bat.
  2. If Windows asks about the firewall, tick "Private networks" only and
     click Allow.
  3. On the PC, click the "Phone" button at the top and scan the QR code with
     the phone's camera. That link signs the phone in (one time).
- Away from home: install Tailscale (free) on the PC and the phone and sign
  in to both with the same account. Restart start-phone.bat; the Phone
  button then shows a second QR code marked "Tailscale". It works from
  anywhere, private and encrypted, with no router changes.
- Every device other than the PC needs the access code once (8 wrong tries
  lock that device for 15 minutes). Lost a phone or shared the code? Click
  "Sign out all phones" in the Phone panel, or delete phone_access.json.
- Add it to the home screen so it opens like an app:
  iPhone: Safari > Share > Add to Home Screen (it asks for the code once).
  Android: Chrome > menu > Add to Home screen.
- Never forward the port on your router, and don't use it on public Wi-Fi
  without Tailscale. The PC must stay on (set Windows sleep to "Never" while
  the market is open).
- The phone layout: Simple mode shows the price chips, the chart and the game
  plan below it (scroll down). Tables in the Trade view scroll sideways.

## Chart features

- Timeframes: 1m 5m 15m 30m 1h 4h D W M (1h/4h bars start at the 9:30 ET open,
  like thinkorswim). Your last choice is remembered.
- "Pre / post" toggle (on by default): pre-market (from 4:00 am ET / 3:00 am CT)
  and after-hours (to 8:00 pm ET / 7:00 pm CT) candles on intraday charts, in
  muted colors. 1m shows the last two dates so you see yesterday's session plus
  this morning's pre-market. 1h/4h pre-market bars stay separate from the open.
  VWAP stays the standard regular-session VWAP (from the 9:30 ET open).
- Volume bars, session VWAP (intraday), and an O/H/L/C/Vol readout at the top
  left that follows your mouse.
- "Next" chips show the nearest key level above and below price and the distance.
- Toggles: GEX levels, Walls, Flip, PDH/PDL, VWAP, Volume, Expected move,
  GEX history, GEX panel.
- Expected move: daily (white dashed) and weekly (gray dashed) bands from the
  at-the-money straddle, centered on the previous close. They are locked the
  first time the dashboard reads them each day / week (start it before the
  open for textbook bands). Saved in history\expected_moves.json.
- GEX history: the panel under the chart plots net GEX through the day (one
  point per minute while the dashboard runs) and lists wall moves and regime
  flips. Saved in the history folder, one file per symbol per day.
- Alerts (bell button): sound / toast / optional desktop pop-up when price
  crosses the flip, walls, top levels, PDH/PDL or expected-move bands, and when
  a wall moves or the gamma regime flips. Works while the page is open (it can
  be in a background tab). Each level alerts at most once every 5 minutes.

## Simple mode, game plan and live setups

- Two views, switch at the top left: Simple (default) and Pro. The first time
  you open the dashboard it asks which one you want. The ? button explains
  every term in plain English.
- Simple: the chart shows only the scored key levels (1-5 stars, red =
  resistance above price, green = support below, yellow dashed = GEX flip),
  plus your positions. The right panel shows today's game plan.
- Pro: every tool and setting as before. The "Plan" button shows the game
  plan in place of the GEX panel.
- Game plan (updates with every refresh):
  * Headline: what kind of day to expect (range, trend, volatile, stretched,
    at the flip) and how to trade it.
  * Bias (bullish / bearish / neutral) with the reasons: VWAP, 5-min EMA 9 vs
    21, above/below the flip, and how stretched price is in its expected move.
  * Key levels: nearby levels merged into zones and rated by GEX size, how
    many levels sit at the same price, and (after 8+ logged days) how that
    kind of level has held in your level log.
  * If / then: entry, stop, targets and reward:risk for the main scenarios.
    "Plan this" opens the Trade planner with them filled in. Scenarios with
    reward:risk under 1 are flagged instead.
  * Intraday (0-1 DTE) and swing (1-7 day) ideas. Swing ideas can open the
    Spread builder.
- Live setups (during market hours, on completed 5-minute bars only):
  bounce / rejection at a 3+ star level in positive gamma, breakout /
  breakdown through one on above-average volume, GEX flip reclaim / loss, and
  squeeze fired. Each has entry, stop, target (the next 2+ star level) and
  reward:risk (only 1.0 or better is shown). Status changes to target hit,
  stopped (if a bar touches both, it counts as stopped) or expired (90 min).
- Everything is rules-based and an estimate, not advice. Orders stay in
  thinkorswim.

## Edge tracker and volatility check (Trade > Edge tab)

- Scores every setup automatically so you can see which ones have actually
  made money on your symbols:
  * Each finished day, the levels the dashboard saved that morning are
    replayed bar by bar with the same rules as the live setups (only bars
    after the levels were saved count, so nothing later in the day leaks in).
  * Setups the plan showed you live are saved with the real option quotes at
    that moment, and scored three ways in dollars: a single option at the
    money, a debit spread to the target, and a credit spread sold beyond the
    stop (bought at the ask, sold at the bid, spread paid again to close; the
    exit is estimated with the option's implied volatility; no commissions).
- Result rule (same as the live setup cards): target or stop, whichever a
  5-minute bar touches first (a bar touching both counts as stopped),
  otherwise closed after 90 minutes or at the end of the session.
- For each setup type: signals, win rate, average win and loss (in R, units
  of risk), expectancy (average R per signal), a 90% range, the worst result,
  and breakdowns by gamma regime, level stars, time of day and volatility.
- Verdicts need at least 20 signals: Proven edge (whole 90% range above 0),
  Losing (whole range below 0), otherwise positive / negative so far.
  Losing setups lose their "Plan this" button on the plan.
- Volatility check: implied volatility vs a forecast from the last 5, 10 and
  20 days' moves. Rich (1.25x or more): spreads usually fit better than single
  options. Cheap (0.85x or less): buying options is favored.
- Files: history/edge_<SYMBOL>_<days>d.json. It replays up to 60 saved days;
  days older than Schwab's 5-minute history are marked "no data". Days saved
  before this version only kept the main levels and are marked approximate.

## Close estimate ("Close est." chip and pink/lilac dotted lines)

- For the nearest expiration (0DTE on most days), from open interest only.
- Pin: the strike with the most open interest (calls + puts) for that
  expiration inside the remaining expected move. Open interest is fixed for the
  day, so the pin is stable; hedging of that open interest (especially when
  dealers are long gamma, above the flip) tends to hold price near it late in
  the day.
- Max pain: the price where all of that expiration's options are worth the
  least in total, i.e. where option sellers keep the most premium.
  It uses every strike of that expiration (one extra Schwab request, at most
  every 30 minutes, since open interest doesn't change during the day).
- Most useful in the last 1-2 hours, when price is above the flip and the
  two agree. Below the flip, on news, or with a big trend day it can fail.
  It is an estimate, not a prediction.

## Dealers: standard / flow (toolbar)

- Standard (default): the usual GEX assumption, dealers long every call and
  short every put. This is what most GEX sites show.
- Flow: an estimate of the real dealer book. While the app runs during the
  session it records bought/sold flow per contract (Trade > Flow) and saves it
  in the history folder. The next morning, when open interest updates, new
  contracts are assigned to the side that traded aggressively (customers
  buying = dealers short, customers selling = dealers long); falling open
  interest shrinks positions proportionally. Contracts with no recorded flow
  keep the standard assumption. The chip shows how much of the open interest
  is tracked; it starts at 0% and builds up each trading day the app runs.
- With "Est. today" on, today's volume is signed by today's flow.
- Trade > Flow shows the overnight open-interest change per strike next to
  the previous day's flow: which positions were really opened or closed.
- The flow stream watches the nearest 3 expirations, 16 strikes each side
  (config.json: "flow_expirations", "flow_strikes_each_side").
- GEX history and the level log always use the standard model.
- It is an estimate: only exchanges know who actually traded.

## Indicators (click "Indicators" at the end of the chart toolbar)

- On the price chart: up to 4 EMAs (default 9 / 21 / 50 / 200, any length),
  Bollinger Bands (20, 2), Keltner Channels (20, 1.5 x average true range, thinkorswim defaults), VWAP +/-1 and
  +/-2 standard-deviation bands, and the opening range (5/15/30/60 min).
- Panels under the chart: RSI (14), MACD (12, 26, 9) and a TTM-style Squeeze.
  Squeeze: the strip along the bottom is red while Bollinger Bands are inside
  the Keltner Channels (volatility compressed) and turns green when it fires;
  the bars show momentum (cyan/blue above zero, yellow/red below).
- ATR shows in the price readout (typical bar size; useful for stop distance).
- Values follow your mouse in the readout and panel headers. Panels scroll and
  zoom with the main chart. Settings are remembered; "Reset to defaults" in
  the menu. Defaults: the 4 EMAs, ATR, RSI and Squeeze.
- Calculated in your browser from the candles on screen (no extra Schwab
  calls). They use thinkorswim-style math (EMA seeded with an SMA, Wilder RSI
  and ATR), so values should be very close to thinkorswim. EMAs, BB, RSI, MACD
  include pre/post bars when "Pre / post" is on (like thinkorswim with
  extended hours on); VWAP bands and opening range use the regular session.
- Long EMAs need enough bars: EMA 200 on 1m only covers the last few days.
- During live 1m streaming the indicators update at each refresh (every 30s).

## Export levels (thinkorswim / TradingView)

- Click "Export levels" -> pick thinkorswim or TradingView -> Copy.
- thinkorswim: Studies -> Edit Studies -> Create -> paste -> OK.
  TradingView: Pine Editor -> New indicator -> paste -> Save -> Add to chart.
- The script has today's walls, flip, top GEX levels, expected-move bands and
  PDH/PDL as fixed numbers, so it's tiny and fast. Paste a fresh copy each
  morning (it is also saved in the exports folder).
- By default the lines only show on the symbol they were made for.

## Scanner

- Click "Scanner" to rank a watchlist (edit the box, press Scan) by net GEX,
  regime, distance to flip/walls, expected move and where price sits inside
  it. Click a row to open that symbol on the chart. Refreshes every 60s.
- Uses the "Next N days" setting from the top bar.

## Trade view (click "Trade")

Order entry stays in thinkorswim: every contract has a "Copy .QQQ261127C640"
button. Paste that symbol into Active Trader / the Trade tab and place the
order yourself.
- Cards at the top: gamma regime, next level above/below, 0DTE time decay
  ($ per hour for the at-the-money straddle and call, time to expiry), and how
  much of today's expected move is already used.
- (1) Trade planner: pick Long call or Long put. Target and stop default to the
  next GEX level in each direction (change them or type your own), pick how
  soon you expect the move. Every candidate contract shows bid/ask, spread,
  delta, IV, open interest, cost, estimated P/L at target and at stop,
  % return, reward:risk and breakeven. "Liquid only" hides wide/thin ones.
- (2) Spread builder: bull call / bear put debit spreads toward the next
  levels, bull put / bear call credit spreads sold beyond both the wall and
  the expected move to that expiration (its at-the-money straddle, measured
  from the current price), and an iron condor between them. Shows debit/credit
  (mid and natural), max profit/loss, breakevens, rough probability of profit,
  a payoff chart with the GEX levels, and the matching thinkorswim order text.
  "Fits regime" marks debit spreads in negative gamma and credit spreads in
  positive gamma.
- (3) Option chain: calls and puts around the money for any expiration,
  strikes colored by net GEX with CW/PW/FLIP/LVL tags, thin contracts faded
  (or hidden). Click any price to copy that contract's thinkorswim symbol.
- P/L numbers are estimates (Black-Scholes with each contract's IV, buying at
  mid, selling at the bid). Planning aid only, not financial advice.

## Live streaming, positions and flow (needs "Accounts and Trading Production")

- After adding that product to your Schwab app, log in once more so the new
  permission is included: close the black window, delete schwab_token.json in
  this folder, run start.bat and log in.
- Streaming is ON by default (set "streaming": false in config.json to turn
  it off). "LIVE" at the top right means it's working.
- Everything here is read-only: the program never places, changes or
  cancels orders. The positions tab, the journal and the risk guard need this
  product too.

## More Trade view tabs

- (4) My positions: account value, day P/L, risk per underlying (delta in
  shares and dollars, gamma, theta per day, vega), each position with P/L,
  greeks, DTE and breakeven. Your strikes and breakevens are also drawn on the
  chart (toggle "My positions"). Account numbers show only the last 4 digits.
- (5) Flow: estimated premium bought vs sold by strike (calls bought + puts
  sold = bullish, puts bought + calls sold = bearish) and a list of large
  trades, from Schwab's live option quotes for the nearest 3 expirations,
  +/-16 strikes (config.json: "flow_expirations", "flow_strikes_each_side"). Estimate: trades at/near the ask count as bought, at/near the
  bid as sold. It only covers what the dashboard saw since it started.
- (6) Level log: each morning's first levels are saved, then checked against
  5-minute bars: touched or not, held or broke, and the bounce within 30
  minutes. Stats show hold rates per level type. Builds up day by day.

## Opportunities scanner ("Opportunities" button, top bar)

- Scans your watchlist and lists the strongest option trades, ranked, each as:
  SYMBOL - BUY CALL/PUT - strike - expiration - entry - targets 1 / 2 - stop -
  estimated win probability - day trade or swing.
- Your watchlist: in thinkorswim, open the watchlist's menu -> Export to file,
  and save the .csv into this folder with "watchlist" in its name (e.g. the
  default 2026-11-29-watchlist.csv). The newest such file is used; export again
  any time and it's picked up on the next scan. (Or set "watchlist_file" in
  config.json.) Schwab's API can't read thinkorswim watchlists directly.
- Swing trades (2-10 days): five setups on the last completed daily bar, each
  backtested on that stock's own ~5 years of daily bars with the same rules:
    Pullback to the 20-day EMA in a trend, Breakout of the 20-day range on 1.5x
    volume, Mean reversion (2-day RSI under 10 above the 200-day / over 90 below
    it), Bollinger band re-entry, and Squeeze release. Calls and puts.
  Entry = next open; stop and targets in ATRs (average daily range); stop is
  checked first inside a bar; gaps fill at the open; time exit after the
  holding period. A "win" = exiting at +0.3R or better.
- Today's top movers (on by default, "+ today's top movers"): the day's top 10
  gainers, losers and volume leaders of the S&P 500 and the Nasdaq Composite
  (Schwab movers) are scanned too, up to 30 that aren't on your watchlist. They
  are collected during the session and kept for the after-close scan (when
  today's bar is complete). Trades on them are tagged "today's top gainer...".
- Day trades: the dashboard's live GEX setups (bounce/rejection, breakout,
  flip, squeeze) on the liquid names of your watchlist (up to 15: SPY, QQQ,
  IWM, NVDA, TSLA, AAPL, AMD, META, MSFT, AMZN, GOOGL, AVGO, PLTR, MU, ...),
  every 5 minutes during the session. Their track record comes from the Edge
  tracker and builds up from the days the dashboard runs.
- Contract: swing = expiration ~30 days out (14-50), delta ~0.65; day trade =
  0-1 days, delta ~0.55. Only liquid contracts (open interest, spread at most
  ~8% of the price, premium $0.30+). Entry = the mid price. Stop and targets =
  the option re-priced (Black-Scholes, its own IV) at the stock's stop and
  targets after the time it typically takes to get there, so time decay is in.
- Estimated win probability = the LOWER of (1) the setup's track record on that
  stock and (2) the market odds: the chance, from the option's implied
  volatility, that the stock reaches Target 2 before the stop.
- Filters (top of the view): minimum win probability (default 60%), minimum
  past trades (20), minimum average result (+0.05R). Trades below them are
  listed under "Watching" with the reason. You can set 80%, but expect very
  few trades: buying calls/puts rarely wins that often, and the scanner won't
  inflate the numbers. Ranked by expected profit per $1 risked on the option,
  scaled by how much history backs it, with small bonuses for trading with the
  market (SPY trend), options flow agreeing and high volume.
- Warnings: against the market trend, and an event (earnings/news) priced into
  the option before expiration (those don't qualify).
- Schedule: at start-up, 9:45 am ET, hourly during the session, after the
  close (16:10 ET); day trades every 5 minutes in the session. "Scan now" any
  time. The first scan of the day downloads daily history for every symbol
  (about 2 minutes for ~200 symbols); later scans reuse it.
- Alerts: a sound and a pop-up on the page when a new trade qualifies (once per
  trade), and optionally a Windows notification ("Enable desktop alerts").
  They work while the dashboard page is open, even in a background tab.
- The scanner keeps its own record: every qualifying swing pick is saved and
  scored after its holding period (history\opps_log.json).
- It never places orders. Estimates, not guarantees.

## Futures levels ("Futures" button, Pro mode)

- Today's GEX levels in futures prices: SPX and SPY levels on /ES, NDX and QQQ levels
  on /NQ. The same prices work on /MES and /MNQ (same index, smaller contract).
- Index options (SPX, NDX) are converted with the basis (futures price minus index
  price, in points); ETF options (SPY, QQQ) with the ratio (futures / ETF). Rounded
  to the 0.25 tick.
- The cash index is only priced during regular hours, so the offset is measured then
  and saved (history\futures_offsets.json). Pre-market and overnight the last saved
  offset is used and its time is shown; the very first time, before any regular
  session has been seen, the live offset is used and marked approximate.
- "Copy thinkorswim" / "Copy TradingView" give a level script for the futures chart.
- Needs futures quotes on your Schwab account (if thinkorswim shows /ES prices, it works).

## Daily risk guard (the "Risk" chip in the top bar)

- Click it to turn it on and set a maximum daily loss ($), a maximum number of trades
  per day, and when to warn (default 80% of a limit).
- Day P/L = your accounts' net liquidation value now minus at the start of the day,
  so trades you already closed count. Deposits/withdrawals made today also move it.
- Trades are counted from the journal (each new opening order = one trade).
- Amber near a limit, red with a banner and a sound when one is hit. It only warns:
  it never places, changes or blocks orders. Settings: history\risk.json.

## Trade journal (Trade > (8) Journal)

- Reads your filled trades from Schwab (read-only, the last 60 days the first time,
  then new ones at most once a minute) and pairs them into round trips per contract,
  first-in-first-out. P/L includes commissions and fees.
- For each trade, the conditions at entry: gamma regime and distance to the flip and
  walls (from the GEX history the dashboard saved that minute), the dashboard setup
  that fired just before it in the same direction, and IV rich / cheap.
  These only exist for times the dashboard was running.
- Rule checks: no setup, bought options while IV was rich, sold while cheap,
  breakout trades in positive gamma, fades in negative gamma, opened after the daily
  loss limit or over the trade limit, 0DTE opened in the last 30 minutes.
- Stats: P/L, win rate and per-trade result overall, when you followed your rules vs
  broke one, and by regime, flip side, setup, time of day, IV, position type and
  underlying. Type a note on any trade (saved in history\journal_notes.json).
- Fills are saved in history\journal_fills.json, so the context is kept for good.

## Dealer greeks (Trade > (9) Dealer greeks)

- Charm: the dealers' hedge buying/selling from time passing alone (price and IV
  unchanged), until today's close (or the next close after hours). Biggest on
  expiration day. 0DTE is measured to 30 minutes before the close.
- Vanna: the dealers' hedge buying/selling if implied volatility falls 1 point
  (reverse the sign for a 1-point rise). Explains "vanna rallies" after events.
- Gamma roll-off: how much of the gamma expires with the nearest expiration, by
  Friday, and by the next monthly / quarterly OPEX, plus where the call wall, put wall
  and flip would be once the nearest expiration is gone.
- By expiration and by strike. Same dealer model and expirations window as the chart.
  $ millions, + = dealers buy. Black-Scholes with each contract's IV.

## IV skew (Trade > (10) IV skew)

- Skew: 25-delta put IV minus 25-delta call IV for the expiration nearest 30 days.
- At-the-money IV and the expected move per expiration; term structure shape
  (normal / flat / inverted).
- Charts: the IV smile (nearest and ~30-day expirations) and the term structure.
- One reading is saved each trading day after 10:00 ET (history\iv_history.json);
  after 5+ days the cards say how today compares with them.

## Events and IV

- Event detection: if one expiration's IV implies a much bigger move than the
  others (earnings, CPI, FOMC...), a "Event priced" chip shows the implied
  move and dates. Also in the Scanner (Event column) and Trade view.
- Trade planner "IV at exit": Same as now / After event (IV crush) / 20%
  lower / 20% higher. "After event" uses the IV the options imply once the
  event has passed.
- "Est. today" toggle (chart toolbar): also counts half of today's option
  volume as new positions, since open interest only updates overnight. An
  estimate; the history panel and level log always use plain open interest.

## Daily use

- Double-click start.bat and leave the black window open while you trade.
- Buttons: QQQ, SPY, SPX, IWM, or type any symbol and press Enter.
- "Next expiration / 7 / 30 / 60 days" picks which expirations count.
  Bullflow-style totals: use 30 days. Pure intraday 0DTE read: Next expiration.
- To stop: close the black window (or press Ctrl+C in it).

## Keep private

- config.json and schwab_token.json give access to your Schwab account data.
  Don't share or upload them.

## Good to know

- Half days / holidays: the Trade view reads today's real closing time from
  Schwab (e.g. 1:00 pm ET the day after Thanksgiving) for "reach target by
  the close" and the decay clock.
- SPX/NDX/RUT request more strikes (their strikes are 5-25 points apart) so
  the levels cover about +/-6% like QQQ.
- If Schwab refuses a long price history (e.g. 4h), the dashboard retries
  with less history; if price history fails completely, the GEX levels still
  show with a notice at the top.
- Adjusted (non-standard) option contracts are left out of the GEX.

## How the numbers are calculated

- GEX per contract = open interest x 100 x gamma x price^2 x 1% (in $ millions).
  Calls count as positive and puts as negative (dealers long calls, short puts).
- Gamma uses each contract's own implied volatility from Schwab.
- The flip is where total GEX crosses zero when the price is moved up and down
  across +/-6%. If it's outside that range, the page says so.
- Open interest updates once a day before the open. Volume during the day is
  new positioning that open interest doesn't show until the next morning.
- Estimates only. Not financial advice.

## Files

```
  server.py            web server + Schwab connection
  gex.py               GEX math
  candles.py           price history for every timeframe
  history.py           intraday GEX history + expected-move locks
  export.py            thinkorswim / TradingView level scripts
  trade.py             option-chain data for the Trade view
  accounts.py          read-only positions, P/L and greeks
  flow.py              option-flow estimate from the live quote stream
  dealer.py            flow-adjusted dealer positioning (Dealers: flow)
  levellog.py          daily level hold/break log
  plan.py              game plan, key-level stars and live setups
  edge.py              edge tracker and volatility check
  phone.py             phone access (start-phone.bat)
  futures.py           GEX levels in /ES and /NQ prices
  journal.py           trade journal from your Schwab fills
  risk.py              daily risk guard
  static/extras.js     Futures, risk chip, Journal / Dealer greeks / IV skew tabs
  opps.py              Opportunities scanner (setups, backtests, contracts, odds)
  static/opps.js       Opportunities view and new-trade alerts
  static/trade.js      Trade view (planner, spreads, chain, decay)
  static/plan.js, edge.js, indicators.js, phone.js   other parts of the page
  exports\             saved level scripts (created automatically)
  history\             saved history (created automatically)
  static/index.html    the page
  demo_chain.json      sample data for start-demo.bat
  start.bat            run live
  start-demo.bat       run with sample data
```
