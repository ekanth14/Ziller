<p align="center">
  <img src="docs/images/zillers-brand-hero.png" alt="ZILLERS logo" width="380" />
</p>

<h1 align="center">ZILLERS</h1>

<p align="center">
  A self-hosted crypto research and trading terminal for Binance Spot.<br />
  It trades with <strong>paper money</strong> or on the <strong>Binance Spot testnet</strong>. It does not trade real money.
</p>

<p align="center">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.11%20%7C%203.12-1f2937.svg" alt="Python 3.11 or 3.12" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-1f2937.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/modes-observe%20%7C%20paper%20%7C%20testnet-2ee6a6.svg" alt="Modes: observe, paper, testnet" />
</p>

<p align="center">
  <a href="https://zillers.zienorganisation.online">Website</a> ·
  <a href="docs/ALGORITHMS_AND_DECISION_ARCHITECTURE.md">How it works in detail</a> ·
  <a href="docs/RUNBOOK.md">Runbook</a> ·
  <a href="CHANGES.md">Change log</a>
</p>

<p align="center">
  Built by <a href="https://github.com/ekanth14">Ekanth B S</a> under <a href="https://ziennexus.app/">Zien Organisation</a>
</p>

![The ZILLERS Action Desk: a Bitcoin chart with indicators, four rule models voting, and the resulting decision](docs/images/screen-desk.webp)

> **Disclaimer.** ZILLERS is experimental software for education and personal research. It is not investment or financial advice. Crypto assets are volatile and can lose all their value. Consult a licensed financial adviser and a tax professional.

## What it does

- **Reads the market.** Live prices and candles from Binance, with the main coins checked against Coinbase and Kraken. If a feed goes stale, the screen says so instead of showing an old number.
- **Finds and tests ideas.** A scanner ranks every Binance USDT pair, and the Strategy Lab backtests 91 strategies with fees, out-of-sample splits and corrections for luck.
- **Trades automatically.** A fleet of small bots turns signals into trades. Every trade has to pass an AI debate and fixed risk rules first.
- **Learns only to be more careful.** Each hour it replays its past decisions and finds the situations that lost money. It then avoids or shrinks those trades. It never adds or enlarges one.
- **Stops when something is wrong.** A durable emergency halt stays on across restarts until the admin clears it.

## Screens

Captured on 22 December 2026 from the running app, with the kill switch on.

### Strategy Lab

91 strategies on real candles, next to buy and hold. Each row shows returns, risk and both in-sample and out-of-sample results. The line above the table says whether any strategy beats random timing. In this run, none did.

![Strategy Lab: equity curves and a table of backtested strategies](docs/images/screen-lab.webp)

### Scanner

Every Binance USDT pair, ranked, with the reason each coin was picked or rejected.

![Scanner: ranked coins and a table of all USDT pairs with their status](docs/images/screen-scanner.webp)

### Markets

CME futures positioning, the US macro calendar, the Treasury yield curve, the dollar and coin rotation. This page is background only and does not trigger trades.

![Markets page: CME crypto futures positioning by trader group and upcoming FOMC dates](docs/images/screen-markets.webp)

### System

START ALL tests every part before the bots start and reports what failed. Here one model timed out, so the report says 25 of 26.

![System page: the START ALL self-test report](docs/images/screen-system.webp)

There are also **Live** (open trades and the bots' work), **Bots** (grid and DCA paper bots, per-strategy budgets) and **P&L** pages.

## How a trade is decided

```mermaid
flowchart LR
    A[Live candles] --> B[Signals<br/>trend, quant, promoted Lab strategies]
    B --> C[Strategy<br/>entry, stop, target]
    C --> D[AI debate<br/>bull, bear, risk]
    D --> E[Risk rules<br/>fixed limits]
    E --> F[Execution<br/>paper or testnet]
    F --> G[Journal<br/>and alerts]
    G -. lessons can only block or shrink .-> E
```

- **The AI can say no, but it cannot create or size a trade.** A timeout or an unclear answer counts as no.
- **No looking ahead.** Backtests and the desk's paper book decide on closed candles and fill at the next open.
- **Spot only.** No short selling and no leverage.

### Risk rules

| Rule | Default |
| :--- | :--- |
| Largest single order | 5% of the account |
| Largest holding in one coin | 15% of the account |
| Open positions | 3 |
| Risk per trade | 0.5% of the account |
| Daily loss limit | 3% |
| Drawdown limit | 10% |
| Correlation with open positions | at most 0.85 |
| Coin's 24-hour volume | at least $100,000 |

The fund-size profile and learned lessons work on top of these. They can only block or shrink a trade, with one exception: for a very small account, the order limit is raised just enough to meet Binance's minimum order.

On testnet, a coin is also skipped when its testnet price is too far from the real price, because the stop and target would no longer fit.

### Real money

The app starts only in OBSERVE, PAPER or TESTNET mode, and it refuses to start when `EXCHANGE_API_KEY` or `EXCHANGE_API_SECRET` is set. The code also has a five-gate check meant for any future live mode: an explicit setting, API keys, at least 28 days and 100 trades of profitable paper results, a fresh admin sign-in and a typed confirmation.

## Quick start

You need Python 3.11 or 3.12, and [Ollama](https://ollama.com) for the AI debate. Without Ollama the dashboard runs, but START ALL will not start the fleet.

| Install | How |
| :--- | :--- |
| **Windows app** | Download the zip from the [latest release](https://github.com/ekanth14/Ziller/releases/latest), run `setup.bat`, then open `ZILLERS.exe`. It is not code-signed, so Windows may warn about it or block it; `start-in-browser.bat` works without it |
| **npm** (Windows, macOS, Linux) | `npm install -g https://github.com/ekanth14/Ziller/releases/download/v1.0.0/ekanth14-ziller-1.0.0.tgz`, then `zillers setup` and `zillers`. More in the [package notes](packaging/npm/README.md) |
| **Docker** | `ghcr.io/ekanth14/ziller`, see [Docker](#docker) |
| **From source** | The steps below |

```powershell
git clone https://github.com/ekanth14/Ziller.git
cd Ziller
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
```

Open `.env` and fill in `ADMIN_EMAIL` and `ADMIN_INITIAL_PASSWORD`. ZILLERS does not start without both. The password needs at least 12 characters, and you will be asked to change it when you first sign in. Then start ZILLERS:

```powershell
ollama pull qwen3:8b
.venv\Scripts\python -m cryptoscope.dashboard --port 8900
```

Open <http://localhost:8900>, sign in, go to **System**, choose **PAPER** and press **START ALL**.

**Testnet:** create free keys at [testnet.binance.vision](https://testnet.binance.vision), put them in `BINANCE_TESTNET_API_KEY` and `BINANCE_TESTNET_API_SECRET`, and choose **TESTNET** instead. Testnet prices can be far from real ones, so use PAPER to judge a strategy.

### Windows extras

| What | Command |
| :--- | :--- |
| Build the desktop app, `dist\ZILLERS.exe`, which opens the dashboard in its own window and restarts it after a crash | `powershell -ExecutionPolicy Bypass -File desktop_app\build.ps1` |
| Stop ZILLERS and its fleet | `powershell -ExecutionPolicy Bypass -File scripts\zillers_stop.ps1` |
| Back up the trading records every day at 20:30 | `powershell -ExecutionPolicy Bypass -File scripts\schedule_daily_backup.ps1` |

Restore steps are in the [runbook](docs/RUNBOOK.md).

### Docker

Fill in `.env` as above, in a folder of your choice ([template](.env.example)). With Ollama running on the same computer:

```bash
docker run -d --name zillers -p 127.0.0.1:8900:8900 --env-file .env -e OLLAMA_HOST=http://host.docker.internal:11434 --add-host host.docker.internal:host-gateway -v zillers_work:/app/work -v zillers_data:/app/data ghcr.io/ekanth14/ziller:latest
```

Or, from a clone, build it and run Ollama in Docker too:

```bash
docker compose --profile full up --build -d
docker compose exec ollama ollama pull qwen3:8b
```

Open <http://localhost:8900>. The port is published to your own computer only. The databases are kept in Docker volumes, so they survive an update. With `docker compose`, put a password that contains `$` in single quotes; with `docker run`, use no quotes.

RESUME, which clears an emergency halt, is refused in Docker. For safety it works only from the computer the server itself runs on, and a container does not count as that. Use the normal install if you plan to run the fleet.

## Settings

Set these in `.env`.

| Setting | Default | What it does |
| :--- | :--- | :--- |
| `ADMIN_EMAIL` | required | Admin account, created on first start |
| `ADMIN_INITIAL_PASSWORD` | required | At least 12 characters, changed at first sign-in |
| `SIGNUP_MODE` | `invite` | `open` also needs `ALLOW_OPEN_SIGNUP=1` |
| `INVITE_CODE` | none | Code for invited sign-ups |
| `TRUST_PROXY` | `false` | Set to `true` only behind a proxy you trust |
| `BINANCE_TESTNET_API_KEY`, `BINANCE_TESTNET_API_SECRET` | none | Needed for TESTNET |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_CHAT_ID`, `TELEGRAM_OWNER_USER_ID` | none | Alerts on Telegram. Set all three or none |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Address of Ollama |
| `OLLAMA_MODEL` | `qwen3:8b` | Local model |
| `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `CEREBRAS_API_KEY`, `NVIDIA_API_KEY`, `MISTRAL_API_KEY` | none | Optional free cloud models, tried before Ollama. See the [router guide](docs/LLM_ROUTER.md) |
| `ZILLERS_LESSONS` | `1` | `0` turns learned lessons off |
| `ZILLERS_TESTNET_LESSON_SHRINK` | `1` | On testnet a lesson halves a trade. `0` makes it block the trade |
| `ZILLERS_MACRO_BLACKOUT` | off | `1` pauses new trades around major US data releases |

The 3% daily loss and 10% drawdown limits are fixed in the code and cannot be changed here. Set the port with `--port`.

## Under the hood

| Language | What it does here |
| :--- | :--- |
| **Python** | The app, bots, exchange and AI calls. Also the fallback when a native library is missing |
| **Rust** | The slow loops of the strategy search, with results identical to Python |
| **C++** | Simulations: Monte Carlo drawdown, Hurst exponent, hidden Markov model |
| **OCaml** | A second version of the risk governor, compared with Python in the start-up self-test |
| **AnTT** (from Anthropic's Rattle) | Machine-checked proofs about a simplified model of the governor's rules |

The native parts are optional. Build them with `python rust/build.py` and `python native/build.py`. The OCaml check and the proofs cover the risk governor, not the RiskBot that decides fleet orders.

**Accounts.** Passwords are hashed with scrypt. Five failed sign-ins lock an account for up to 15 minutes. The server listens only on the computer it runs on, unless you start it with `--host`.

**Costs and Indian tax.** Backtests can apply fees, slippage and Indian crypto tax rules: 31.2% under Section 115BBH with no loss set-off, 1% TDS under Section 194S, and 18% GST on fees. The numbers are estimates, not tax advice.

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

There are 1,388 tests. One of them scans your local reports and logs for pieces of the secrets in your `.env`. It can fail on harmless matches, such as a year or a common word.

## Documentation

| Guide | About |
| :--- | :--- |
| [Algorithms and decisions](docs/ALGORITHMS_AND_DECISION_ARCHITECTURE.md) | Every formula, strategy and risk rule |
| [Runbook](docs/RUNBOOK.md) | Daily operation, backups and restore |
| [Learning agent](docs/LEARNING_AGENT.md) | How lessons are learned and dropped |
| [Model router](docs/LLM_ROUTER.md) | Free cloud models and local Ollama |
| [Research engines](docs/ENGINES.md) | VectorBT, NautilusTrader, HftBacktest and others |
| [Trader and tech guide (PDF)](docs/guides/ZILLERS_Trader_and_Tech_Guide.pdf) | The whole system in one document |
| [Kids guide (PDF)](docs/guides/ZILLERS_Kids_Guide.pdf) | The same ideas in simple words |

## Data sources

[Binance](https://developers.binance.com/docs/binance-spot-api-docs), [Coinbase](https://docs.cdp.coinbase.com/) and [Kraken](https://docs.kraken.com/) for prices, [CoinPaprika](https://api.coinpaprika.com/) and [CoinLore](https://www.coinlore.com/cryptocurrency-data-api) for market caps, the CFTC for futures positioning, the US Treasury for yields, FRED and the Federal Reserve for the macro calendar, and ECB reference rates through [Frankfurter](https://frankfurter.dev/).

## Work with us

Researchers and engineers can propose a model, a paper or a strategy on the [collaboration page](https://zillers.zienorganisation.online/collaborate).

## License

[MIT](LICENSE)
