# GEX Levels

A local dashboard for **dealer gamma exposure (GEX)** and options trade planning. It runs on your own PC and
reads option chains, price history and (read-only) positions from the Charles Schwab Trader API with **your own**
developer keys.

> Not financial advice. For education and personal use only. Not affiliated with or endorsed by Charles Schwab,
> TradingView or any data provider.

## Features
- **Simple mode with a daily game plan:** star-rated key levels, day type and bias with reasons, if/then scenarios with entry/stop/targets, live setups (bounce, breakout, flip, squeeze) and a built-in help guide
- GEX by strike, call wall / put wall, gamma flip and top levels on a live chart
- GEX heatmap across expirations, GEX history through the day
- Candles 1m to monthly with pre/post market, VWAP, EMAs, Bollinger Bands, Keltner, RSI, MACD, TTM-style squeeze
- Expected-move bands from the ATM straddle, IV term-structure event detection
- 0DTE close estimate (open-interest pin and max pain)
- Trade view: trade planner, spread builder (likely fills, liquidity flags, payoff charts), option chain, 0DTE decay
- Positions with Greeks (read-only), flow estimate, level log, multi-symbol scanner
- Export levels to thinkScript and Pine Script
- **Read-only:** it never places, changes or cancels orders

## Try it without an account
Windows: double-click `start-demo.bat`, then open http://127.0.0.1:8050. The demo uses made-up sample data.

## Use it with your own Schwab account
1. Create an app at the Schwab developer portal (Trader API - Individual, callback `https://127.0.0.1:8182`).
2. Copy `config.example.json` to `config.json` and paste your App Key and Secret.
3. Run `start.bat`, log in to Schwab in the browser window that opens, then open http://127.0.0.1:8050.

Your keys (`config.json`) and login token (`schwab_token.json`) stay on your PC and are excluded by `.gitignore`.
Schwab requires a fresh login every 7 days. See `README.txt` for the full guide to every screen.

Requirements: Python 3.10+, packages in `requirements.txt`.

## Notes
- Data from the Schwab Individual API is for your own personal use; don't use this to show data to other people.
- GEX uses the common assumption that dealers are long calls and short puts (or an optional flow-adjusted estimate); it is an estimate, not a prediction. The game plan is rules-based, not financial advice.
- Charts by TradingView Lightweight Charts™ (Apache 2.0, bundled in `static/`).
