This release adds the **Flow** page: order flow, funding across exchanges, and a check of the AI's own numbers. It also corrects funding rates and stops the fleet from buying coins that are about to be delisted.

> Experimental software for education and personal research, not financial advice. It trades on paper or on the Binance testnet only.

## New

- **Who moves the price:** spot buying against perpetual buying and open interest, with the record of each pattern.
- **Funding across five exchanges:** Binance, Bybit, OKX, Bitget and Hyperliquid, after real order-book costs. Paper carry trades let you try a pair with simulated money.
- **Liquidation map and order blocks:** each is compared with chance on the coin you look at.
- **Market profile:** the prices where most trading took place.
- **Large orders:** watches the live book and reports which big orders traded and which were pulled away.
- **AI check and loss review:** the AI's win probabilities against real results, and the costliest losses with their cause.
- **Delisting check:** stops the fleet from buying a coin Binance is about to remove from spot. Your own manual trades are not blocked. `ZILLERS_DELISTING_FILTER=0` turns it off.
- **Trading loop monitor:** warns when something delays the checks on stops.
- **Four more read-only tools** for AI assistants.

The delisting check is the only new feature that affects trading, and it can only block. In our tests the order flow patterns, the liquidation map and the order blocks did no better than chance, so they are information only. [What was measured](https://github.com/ekanth14/Ziller/blob/v1.1.0/docs/FLOW_AND_DERIVATIVES.md)

## Fixed

- **Funding rates:** each contract's own interval is used. Before, every contract was read as 8-hourly, so the yearly rate of 4-hour contracts showed as half.

## Install

You need [Ollama](https://ollama.com) with `ollama pull qwen3:8b` for the AI debate. The dashboard runs without it, but START ALL does not.

**Windows:** download `zillers-1.1.0-windows.zip` below and unpack it. Install [Python 3.12](https://www.python.org/downloads/), run `setup.bat`, fill in the two admin settings, then open `ZILLERS.exe`. The app is not code-signed, so Windows may warn about it or block it. If it does, use `start-in-browser.bat`.

**npm (Windows, macOS, Linux):** needs Node.js 20+ and Python 3.11 or 3.12.

```bash
npm install -g https://github.com/ekanth14/Ziller/releases/download/v1.1.0/ekanth14-ziller-1.1.0.tgz
zillers setup
```

**Docker:** `ghcr.io/ekanth14/ziller:1.1.0`. The [README](https://github.com/ekanth14/Ziller#docker) has the command. RESUME after an emergency halt is refused in Docker, so use another install for the trading fleet.

## Update from 1.0.0

Close open positions and stop ZILLERS first: nothing checks a paper stop while it is off.

- **Windows:** unpack 1.1.0 into a new folder. Copy `.env`, `work` and `data` from the old folder into it, then run `setup.bat`. Keep the old folder until you have checked the new one.
- **npm:** run the two commands above. Your settings and records are kept.
- **Docker:** pull `ghcr.io/ekanth14/ziller:1.1.0`, remove the old container and start a new one with the same volumes.

`SHA256SUMS.txt` lists the checksums. Every change is in [CHANGES.md](https://github.com/ekanth14/Ziller/blob/v1.1.0/CHANGES.md).
