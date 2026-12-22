The first packaged release of ZILLERS, a crypto research and paper-trading terminal that runs on your own computer.

> Experimental software for education and personal research, not financial advice. It trades on paper or on the Binance testnet only.

## Install

You need [Ollama](https://ollama.com) with `ollama pull qwen3:8b` for the AI debate. The dashboard runs without it, but START ALL does not.

**Windows:** download `zillers-1.0.0-windows.zip` below and unpack it. Install [Python 3.12](https://www.python.org/downloads/), run `setup.bat`, fill in the two admin settings, then open `ZILLERS.exe`. The app is not code-signed, so Windows may warn about it or block it. If it does, use `start-in-browser.bat`.

**npm (Windows, macOS, Linux):** needs Node.js 20+ and Python 3.11 or 3.12.

```bash
npm install -g https://github.com/ekanth14/Ziller/releases/download/v1.0.0/ekanth14-ziller-1.0.0.tgz
zillers setup
```

**Docker:** `ghcr.io/ekanth14/ziller:1.0.0`. The [README](https://github.com/ekanth14/Ziller#docker) has the command. RESUME after an emergency halt is refused in Docker, so use another install for the trading fleet.

## What is inside

- Live charts, a scanner for every Binance USDT pair, and a Strategy Lab that backtests 91 strategies with fees and corrections for luck.
- A fleet of bots for PAPER and TESTNET. Every trade passes an AI debate and fixed risk rules, with limits of 3% daily loss and 10% drawdown.
- A kill switch that stays on across restarts until the admin clears it.

`SHA256SUMS.txt` lists the checksums. Every change is in [CHANGES.md](https://github.com/ekanth14/Ziller/blob/v1.0.0/CHANGES.md).
