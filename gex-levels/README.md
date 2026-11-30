# GEX Levels

A live **dealer gamma exposure (GEX)** dashboard that runs on your own PC, using
option-chain data from the Charles Schwab API (the same data thinkorswim uses).

Every 30 seconds it pulls the option chain, computes GEX for the expirations you
pick, and shows it in your browser at `http://127.0.0.1:8050`: candles with the
top GEX levels, Call Wall, Put Wall, GEX Flip, PDH/PDL and expected-move bands,
plus a net-GEX-by-strike panel lined up with the price axis.

> **Not financial advice.** Every number here is an estimate for planning and
> learning. The app is read-only: it never places, changes or cancels orders.

## Features

- **Chart:** 1m to monthly candles, pre/post market, VWAP, volume, EMAs,
  Bollinger, Keltner, RSI, MACD, TTM-style squeeze, opening range
- **GEX levels:** walls, flip, top levels, expected move (daily and weekly),
  intraday GEX history, close estimate (pin and max pain), alerts
- **Simple and Pro modes:** a rules-based game plan with star-rated key levels,
  if/then scenarios and live setups
- **Trade view:** trade planner, spread builder, option chain, 0DTE decay,
  positions and greeks, option flow, level log, edge tracker, journal, dealer
  greeks (charm, vanna, gamma roll-off), IV skew
- **Scanners:** a watchlist GEX scanner and an Opportunities scanner (backtested
  swing setups plus live day-trade setups)
- **Futures levels:** SPX/SPY levels on /ES and NDX/QQQ levels on /NQ
- **Export:** level scripts for thinkorswim (thinkScript) and TradingView (Pine)
- **Phone access:** read-only, with an access code (home Wi-Fi or Tailscale)

## Quick start

1. Install **Python 3.11+** (Windows: tick "Add python.exe to PATH").
2. Download this repo (**Code > Download ZIP**) or clone it:
   ```
   git clone https://github.com/<your-username>/gex-levels.git
   ```
3. **Try the demo** (no Schwab account needed):
   - Windows: double-click `start-demo.bat`
   - macOS / Linux: `./start.sh --demo`
4. **Go live:** create a Schwab developer app (callback URL
   `https://127.0.0.1:8182`), copy `config.example.json` to `config.json`, paste
   your App Key and Secret into it, then run `start.bat` (or `./start.sh`).

### Using tastytrade instead of Schwab

The dashboard can also run on a tastytrade account. In `config.json` set
`"source": "tastytrade"` and fill in the `"tastytrade"` block with an OAuth
client secret and refresh token (on tastytrade.com: My Profile > API > OAuth
Applications, create an app, then create a grant for its refresh token). The
Schwab keys can stay as placeholders. Restart the dashboard to switch; the top
bar shows which source is active.

Differences on tastytrade: no live price stream (the page refreshes on its
normal 15-30s poll), no "today's top movers" in Opportunities, and the journal
reads stock and option fills only (futures fills are skipped). The login banner
is Schwab-only; tastytrade renews its session by itself.

The full step-by-step setup and an explanation of every feature are in
**[docs/USER_GUIDE.md](docs/USER_GUIDE.md)**.

## Your data stays on your computer

These files are created on your PC, give access to your account or hold your
trading data, and are listed in `.gitignore` so they are never committed:

| File / folder | What it holds |
|---|---|
| `config.json` | your Schwab App Key and Secret, or tastytrade client secret and refresh token |
| `schwab_token.json` | your Schwab login token |
| `phone_access.json` | the phone access code |
| `history/` | GEX history, flow, journal fills and notes, risk settings, edge stats |
| `exports/` | saved level scripts |
| `last_chain_*.json` | the last live option chain per symbol |
| `*watchlist*.csv` | your thinkorswim watchlist exports |

If you fork this project, never remove these lines from `.gitignore`. If a key
or token ever gets pushed, reset the App Secret on developer.schwab.com and
delete `schwab_token.json` right away (on tastytrade, revoke the grant and
create a new one).

## Requirements

- Python 3.11 or newer
- A Schwab brokerage account and an approved Schwab developer app, or a
  tastytrade account with an OAuth app (see above)
  (Market Data Production, plus Accounts and Trading Production for streaming,
  positions, flow, journal and risk guard)
- Python packages from `requirements.txt` (installed automatically by the
  start scripts)

## How GEX is calculated

GEX per contract = open interest × 100 × gamma × price² × 1%, in $ millions.
Calls count as positive and puts as negative (the standard assumption: dealers
long calls, short puts). Gamma uses each contract's own implied volatility. The
flip is where total GEX crosses zero as price is moved across ±6%. An optional
"flow" dealer model estimates the real dealer book from recorded option flow.

## License

MIT, see [LICENSE](LICENSE). Charts are made with TradingView Lightweight
Charts™ (Apache 2.0), see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Not affiliated with Charles Schwab or TradingView.
