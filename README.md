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
  <a href="#how-it-works">Flow charts</a> ·
  <a href="#features">Features</a> ·
  <a href="#screens">Screens</a> ·
  <a href="#risk-rules">Risk rules</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#settings">Settings</a>
</p>

<p align="center">
  Built by <a href="https://github.com/ekanth14">Ekanth B S</a> under <a href="https://ziennexus.app/">Zien Organisation</a>
</p>

![The ZILLERS Action Desk: a Bitcoin chart with indicators, four rule models voting, and the resulting decision](docs/images/screen-desk.webp)

> **Disclaimer.** ZILLERS is experimental software for education and personal research. It is not investment or financial advice. Crypto assets are volatile and can lose all their value. Consult a licensed financial adviser and a tax professional.

## What it does

- **Reads the market.** Live prices and candles from Binance, with the main coins checked against Coinbase and Kraken. If a feed goes stale, the screen says so instead of showing an old number.
- **Finds and tests ideas.** A scanner ranks every Binance USDT pair, and the Strategy Lab backtests 91 strategies with fees, out-of-sample splits and corrections for luck.
- **Trades automatically.** A fleet of small bots turns signals into trades. Each one has to pass an AI debate and fixed risk rules first.
- **Learns from its own decisions.** Every hour it replays past decisions and blocks or shrinks the kinds of trades that lost money. A strategy can only grow after it has proven itself on at least 30 closed trades.
- **Stops when something is wrong.** A durable emergency halt stays on across restarts until the admin clears it.
- **Starts from your phone.** An Android app starts and stops it from anywhere, shows your profit and loss, and signs you in on the PC with your fingerprint.

### New in version 1.1.0

- **Flow page.** Shows whether spot buyers or leverage move the price, open interest by exchange, and how each pattern did in the past.
- **Funding across five exchanges.** Compares Binance, Bybit, OKX, Bitget and Hyperliquid after real order-book costs, with paper carry trades to try it.
- **Correct funding rates.** Uses each contract's own interval. Before, every contract was read as 8-hourly, so the yearly rate of 4-hour contracts showed as half.
- **Delisting check.** Stops the fleet from buying a coin Binance is about to remove from the spot market. Your own manual trades are not blocked.
- **Liquidation map and order blocks.** Each is compared with chance on the coin you look at. In our tests neither predicted prices, so they are information only.
- **Market profile.** Shows the prices where most trading took place.
- **Large orders.** Watches the live book for a minute and reports which big orders traded and which were pulled away.
- **AI check and loss review.** Compares the AI's win probabilities with real results, and lists the costliest losses with their cause.
- **Trading loop monitor.** Warns when something delays the checks on stops.
- **Four more read-only tools** for AI assistants: order flow, funding, price zones and the loss review.

Install it from the [latest release](https://github.com/ekanth14/Ziller/releases/latest). The release notes say how to update and keep your records.

### Also new in December 2026

- **Phone app** for Android that starts and stops ZILLERS, shows your profit and loss and replaces typing the password. [See below](#phone-app)
- **Faster selling.** Open trades are checked against the current price every 3 seconds. Before, that price could be two minutes old.
- **Stopping sells everything.** The fleet sells its open trades for USDT before it stops. [See below](#starting-and-stopping)
- **Last price check** that skips a buy when the price moved away while the AI was thinking.
- **No more halts from its own sales.** Selling a coin during the exchange check of every minute could stop the whole TESTNET fleet.
- **Speed panel** on the System page: how old the prices are, and how long the AI and the orders take.
- **Installable packages**: a Windows app, an npm package and a Docker image.
- **Desktop app** that opens ZILLERS in its own window and restarts the dashboard after a crash.
- **Learning agent** that learns from every decision, taken or blocked, and drops lessons that stop being true.
- **Model router** that tries free cloud models first, if you add a key, and falls back to local Ollama.
- **Rust core** for the slow parts of the strategy search.
- **Testnet price check** that skips a coin when its testnet price is too far from the real one.
- **Entry watchdog** that says why no trades are happening.
- **Daily verified backup** of the trading records.

Everything else is in the [change log](CHANGES.md).

## How it works

Dashed lines are feedback or control. Green means a trade can go ahead, red means it stops.

### The whole system

```mermaid
flowchart TB
    subgraph data [Live data]
        BIN[Binance candles<br/>and order books]
        CTX[News, funding, delistings,<br/>market caps, macro dates]
    end
    subgraph research [Research]
        SCAN[Scanner<br/>ranks every USDT pair]
        LAB[Strategy Lab<br/>91 strategies]
    end
    subgraph fleet [Trading fleet]
        SIG[Signals] --> DEB[AI debate]
        DEB --> RISK[Risk rules]
        RISK --> EXE[Execution<br/>paper or testnet]
    end
    JRN[(Journal)]
    LEARN[Learning agent]
    UI[Dashboard and alerts]
    FLOW[Flow page<br/>order flow, funding,<br/>loss review]
    HALT[Emergency halt]

    BIN --> SCAN & LAB & SIG
    CTX --> DEB & RISK
    SCAN -->|coins to trade| SIG
    LAB -->|strategies that passed| SIG
    EXE --> JRN
    JRN --> UI
    JRN --> LEARN
    CTX & JRN --> FLOW
    LEARN -.->|block, shrink or resize| RISK
    HALT -.->|stops| fleet

    classDef go fill:#0f3d2e,stroke:#2ee6a6,color:#eafff6
    classDef stop fill:#4a1717,stroke:#ff7b7b,color:#fff1f1
    class EXE go
    class HALT stop
```

### One trade, from signal to exit

```mermaid
flowchart TD
    A[A candle closes] --> B{{Buy signal from the trend<br/>bot or a promoted<br/>Lab strategy?}}
    B -->|no| W[Wait for the next candle]
    B -->|yes| C[Set entry, stop, target<br/>and time limit]
    C --> D{{Quick checks: coin held,<br/>loss limits, fees, funding,<br/>delisting, testnet price}}
    D -->|fail| X[No trade.<br/>The reason is saved]
    D -->|pass| E{{AI debate: bull, bear<br/>and risk views, plus news<br/>and market analysts}}
    E -->|reject, veto, timeout<br/>or unclear answer| X
    E -->|approve| F{{Risk rules and<br/>learned lessons}}
    F -->|veto| X
    F -->|approve| G[Size the trade:<br/>caps, then cuts for risk]
    G --> P{{Price still close to<br/>the price of the idea?}}
    P -->|no| X
    P -->|yes| H[Buy on paper or testnet]
    H --> I{{Which comes first?<br/>Checked every 3 seconds}}
    I --> S[Stop]
    I --> T[Target]
    I --> L[Time limit<br/>4 hours by default]
    S & T & L --> K[Position closed,<br/>journal and alerts updated]

    classDef go fill:#0f3d2e,stroke:#2ee6a6,color:#eafff6
    classDef stop fill:#4a1717,stroke:#ff7b7b,color:#fff1f1
    class H go
    class X stop
```

- **The AI can say no, but it cannot create or size a trade.**
- **No looking ahead.** Backtests and the desk's paper book decide on closed candles and fill at the next open.
- **Spot only.** No short selling and no leverage.
- **Two exceptions to the debate.** A manual trade by the admin skips it, but not the risk rules. The optional paper test mode ignores its verdict and lifts most limits, so that strategies can be measured. It works only with paper money and is off by default.

### Which AI model answers

```mermaid
flowchart LR
    Q[Debate question] --> A{{Free cloud model with<br/>a key and budget left?}}
    A -->|yes| B[Ask it]
    A -->|no| D[Ask local Ollama]
    B -->|clear answer| V[Approve or reject]
    B -->|error or limit reached| A
    D -->|clear answer| V
    B & D -->|unclear or too late| R[Counts as reject]

    classDef stop fill:#4a1717,stroke:#ff7b7b,color:#fff1f1
    class R stop
```

Without any cloud key, every question goes to Ollama on your own computer.

### How a strategy earns the right to trade

```mermaid
flowchart TD
    R[New ideas from papers<br/>and code, every 3 days] --> G2{{Passes the gate on<br/>at least 2 markets?}}
    G2 -->|no| N2[Dropped]
    G2 -->|yes| A
    A[Strategy Lab<br/>91 built-in strategies<br/>plus discovered ones] --> G{{Passes the gate on this<br/>coin and candle interval?}}
    G -->|no| N[Stays in the Lab]
    G -->|yes| P[Promoted:<br/>the fleet may trade it]
    P -.->|tested again every day| G
    P --> F[Same debate and risk rules<br/>as every other trade]

    classDef go fill:#0f3d2e,stroke:#2ee6a6,color:#eafff6
    classDef stop fill:#4a1717,stroke:#ff7b7b,color:#fff1f1
    class P go
    class N,N2 stop
```

The gate asks for at least 100 out-of-sample trades, a profit after fees, less than a 5% chance that the result is luck (deflated Sharpe) and less than a 30% chance of overfitting (PBO). It is normal for none to pass. Then only the trend bot and your TradingView alerts bring trade ideas. The quant bot's signals are recorded but not traded unless you set `ZILLERS_QUANT_TRADES=1`.

### How it learns

```mermaid
flowchart TD
    A[Every decision,<br/>taken or blocked] --> B[Replay it on the<br/>1-minute candles that<br/>followed, with fees]
    B --> C{{Which situations<br/>lost money?}}
    C -->|strong evidence| D[Block them]
    C -->|early evidence| E[Halve the size]
    C -->|no longer true| F[Drop the lesson]
    T[Closed trades<br/>of each strategy] --> U{{Does it make money<br/>after fees?}}
    U -->|proven| V[Allow larger trades]
    U -->|losing| W[Halve the size]
    U -->|losing with 95% confidence| Y[Switch it off]
    D & E & F & V & W & Y --> R[Next trade's risk rules]
    R -.-> A

    classDef go fill:#0f3d2e,stroke:#2ee6a6,color:#eafff6
    classDef stop fill:#4a1717,stroke:#ff7b7b,color:#fff1f1
    class V go
    class D,Y stop
```

This runs every hour. On testnet, a blocking lesson halves the trade instead, unless you change that. Details are in the [learning agent guide](docs/LEARNING_AGENT.md).

### Starting and stopping

```mermaid
flowchart TD
    S[START ALL on the PC,<br/>or the wheel on the phone] --> T[Test safety, data,<br/>models and bots]
    T --> C{{Critical checks pass?<br/>Kill switch, risk governor,<br/>Binance, Ollama,<br/>debate model}}
    C -->|no| N[Fleet does not start.<br/>The report says why]
    C -->|yes| F[Fleet is trading]
    F --> P{{Kill switch, unclear<br/>exchange order or<br/>lost supervisor?}}
    P -->|no| F
    P -->|yes| H[Emergency halt:<br/>no new trades, even<br/>after a restart]
    H --> R[Admin presses RESUME<br/>with the password, on<br/>the same computer]
    R -->|if the fleet stopped| S
    R -->|if it is still running| F

    classDef go fill:#0f3d2e,stroke:#2ee6a6,color:#eafff6
    classDef stop fill:#4a1717,stroke:#ff7b7b,color:#fff1f1
    class F go
    class N,H stop
```

For TESTNET, the testnet account is a critical check too. The phone can start and stop, but it can never clear an emergency halt.

**When you stop the fleet, it first sells everything it holds for USDT.** It sells at the current price, also at a loss, and pays the usual fees. This can take a minute.

| How ZILLERS stops | Open trades |
| :--- | :--- |
| **STOP** on the System page, **Off** on the phone, `scripts\zillers_stop.ps1`, or closing the window with **Yes** | Sold first |
| Kill switch with **HALT + FLATTEN** | Sold |
| Kill switch with a plain **HALT**, or the autopilot changing its coins | Kept |
| A crash, or the PC shutting down | Kept until the next start |

- **PAPER and TESTNET:** a TESTNET fleet also sells the PAPER trades left from before. A PAPER fleet never sends an order to the exchange, so TESTNET trades stay open with their stop-loss.
- **A coin that can't be sold** is tried three times. If that fails, ZILLERS names it and tries to put its stop-loss back at the exchange. If Binance's testnet gives no clear answer about a sale, ZILLERS also halts, and you have to press RESUME before the next start.
- **Only the fleet's own trades** are sold, not the other coins in your testnet account and not the grid, DCA or carry trades.

## Features

### Research and testing

| Feature | What it does |
| :--- | :--- |
| **Strategy Lab** | Backtests 91 strategies on real candles against buy and hold, with fees and in-sample and out-of-sample results |
| **Strategy verdict** | Tests one strategy against its opposite, random timing and shifted candles, then on future candles nobody has seen |
| **Client trade audit** | Judges a strategy from a CSV of its trades, without knowing its rules |
| **Robustness tools** | Look-ahead check, parameter map, walk-forward, minute-level replay and a cross-check in QuantConnect LEAN |
| **Strategy discovery** | Reads summaries of new papers and code, turns them into rules with the local model and tests them |
| **Factor tools** | Measures price factors, and an agent proposes and tests new ones |
| **Forecast scoreboard** | Compares Chronos, TimesFM and Kronos every night on the same coins |
| **Portfolio Lab and rotation** | Backtests coin mixes with rebalancing, and momentum rotation across coins |
| **Order flow and arbitrage** | Footprint bars, microstructure measures and a price-gap scanner. Research only |
| **Research engines** | VectorBT, NautilusTrader, HftBacktest and TensorTrade, each in its own environment. [Setup](docs/ENGINES.md) |

### Trading

| Feature | What it does |
| :--- | :--- |
| **Scanner and autopilot** | Ranks coins and rescans every 4 hours. The autopilot changes the fleet's coins only when no position is open |
| **Your coin list** | Pin coins to always trade, or keep coins out with `ZILLERS_EXCLUDE_SYMBOLS` |
| **Meme coins** | The most-traded ones join at half size. You choose how many (0 to 10) and how much trading they need |
| **Current prices** | One request every 15 seconds brings the price of every coin. Strategies still decide on closed candles |
| **Fast exits** | Checks every open trade against its stop, target and time limit every 3 seconds, also while the AI is thinking |
| **Last price check** | Skips a buy if the price has moved more than 30% of the stop distance since the idea, up or down |
| **Realistic paper fills** | Uses the live bid, ask and order book, and refuses wide spreads |
| **Manual trades** | The admin can buy, close, move a paper position's stop or target, and pause new trades |
| **Grid and DCA bots** | Paper bots on real 1-minute candles |
| **Strategy controllers** | An on/off switch, budget and coin list for each strategy |
| **TradingView alerts** | An alert becomes a trade idea that goes through the same checks |

### Order flow and funding

These panels are on the **Flow** page. They inform you and never open a trade. The flow patterns, the liquidation map, the order blocks and the AI check show how they did against chance.

| Feature | What it does |
| :--- | :--- |
| **Who moves the price** | Compares spot buying, perpetual buying and open interest, and names the pattern |
| **Funding between exchanges** | Finds coins that pay different funding on Binance, Bybit, OKX, Bitget and Hyperliquid, after real order-book costs |
| **Paper carry trades** | Buys one side and sells the other with simulated money, and warns before a side would be liquidated |
| **Liquidation map** | Estimates where leveraged traders would be forced out |
| **Order blocks and market profile** | Draws zones that never move afterwards, and the prices where most trading took place |
| **Large orders** | Watches the live book and reports whether big orders traded or were pulled away |
| **AI check and loss review** | Compares the AI's probabilities with real results, and lists the costliest losses with their cause |

[What was measured](docs/FLOW_AND_DERIVATIVES.md)

### Safety and reporting

| Feature | What it does |
| :--- | :--- |
| **Kill switch** | Stops the fleet and its AI models. The owner can also halt trading from Telegram |
| **Protections** | Waits after each exit, and pauses trading after repeated stops or losses |
| **Delisting check** | Reads Binance's notices and stops the fleet from buying a coin that is about to leave the spot market |
| **Speed panel** | Shows on the System page how old the prices are and how long the AI and the orders take |
| **Trading loop monitor** | Shows on the Live page if anything delays the checks on stops, and sends an alert |
| **Fund-size profile** | Fits the number and size of positions to the account and to each coin's volume |
| **Entry watchdog** | Explains why trades are not happening and sends an alert when a fault blocks them |
| **P&L page** | Results by coin, hour, weekday and exit reason, plus why trades were blocked |
| **Portfolio risk and markouts** | Shows where the risk sits and whether entries were well timed |
| **India tax view** | Estimates tax on closed paper trades |
| **Alerts** | Trades, halts and price levels on Telegram or [ntfy](https://ntfy.sh) |

### Ways to use it

| Feature | What it does |
| :--- | :--- |
| **Dashboard** | Nine pages in the browser, in IST or UTC and in rupees or dollars |
| **Desktop app** | The same dashboard in its own Windows window |
| **Phone app** | Start, stop and sign in from an Android phone with your fingerprint, and see your profit and loss. [See below](#phone-app) |
| **ZILLERS Terminal** | A separate practice terminal for Windows. You type short codes, trade by hand with practice money at live prices, and it needs no server. [See below](#zillers-terminal) |
| **AI assistants** | A read-only MCP server lets Claude and other assistants read your results. It cannot trade. Start it with `python -m cryptoscope.mcp` |
| **Terminal view** | A read-only version for the command line. Install `requirements-research.txt`, then run `python -m cryptoscope.tui --url http://127.0.0.1:8900` |

## Screens

Captured on 22 December 2026 from the running app, with the kill switch on.

### Strategy Lab

91 strategies on real candles, next to buy and hold. Each row shows returns, risk and both in-sample and out-of-sample results. The line above the table says whether any strategy beats random timing. In this run, none did.

![Strategy Lab: equity curves and a table of backtested strategies](docs/images/screen-lab.webp)

### Scanner

Every Binance USDT pair, ranked, with the reason each coin was picked or rejected.

![Scanner: ranked coins and a table of all USDT pairs with their status](docs/images/screen-scanner.webp)

### Flow

Price, order flow and open interest for one coin, and an estimate of where leveraged traders would be forced out. Captured on 23 December 2026.

![Flow: price, spot and perpetual order flow, open interest by exchange and the estimated liquidation map](docs/images/screen-flow.webp)

### Markets

CME futures positioning, the US macro calendar, the Treasury yield curve, the dollar and coin rotation. This page is background only and does not trigger trades.

![Markets page: CME crypto futures positioning by trader group and upcoming FOMC dates](docs/images/screen-markets.webp)

### System

START ALL tests every part before the bots start and reports what failed. Here one model timed out, so the report says 25 of 26. The page also pairs your phone and shows how fast prices, the AI and orders are.

![System page: the START ALL self-test report](docs/images/screen-system.webp)

There are also **Live** (open trades and the bots' work), **Bots** (grid and DCA paper bots, per-strategy budgets) and **P&L** pages.

## Risk rules

| Rule | Default |
| :--- | :--- |
| Largest single order | 5% of the account. Up to twice that for a strategy with a proven profit on 30 or more closed trades |
| Largest holding in one coin | 15% of the account |
| Open positions | 3, one per coin. Can be lifted, see below |
| New positions per day | 12. Lifted together with the limit above |
| Money in use | open trades and waiting orders together never cost more than the account is worth |
| Risk per trade | 0.5% of the account |
| Loss if every open stop is hit at once | 2% of the account |
| Daily loss limit | 3% of the account, then no new trades until the next day (UTC) |
| Drawdown limit | 10%, then no new trades |
| Correlation with open positions | at most 0.85. Known only for BTC, ETH and SOL, so it does not cover other coins |
| Coins the scanner may pick | up to 100 coins, each with at least $10 million traded in 24 hours, a spread of at most 0.15%, and $5,000 of orders near the price |

You can lift the limit on the number of trades for PAPER and TESTNET. The account's own money is then the limit, and every other rule in the table stays. You can also let the scanner pick more coins by lowering the volume they need, to $1 million at the least. The spread, order-book and cost checks stay. Meme coins have their own settings. Restart the fleet to apply a change:

```powershell
python -m cryptoscope.execution.paper_capital --position-limit off
python -m cryptoscope.desk.fleet_coins --picks 100 --min-volume 1000000
python -m cryptoscope.desk.meme_coins --picks 10 --min-volume 1000000
```

Learned lessons and the fund-size profile work on top of these and can only block or shrink a trade. Two things can raise the order limit: a strategy with a proven profit, as shown above, and a very small account, whose limit rises just enough to meet Binance's minimum order.

On testnet, a coin is also skipped when its testnet price is too far from the real price, because the stop and target would no longer fit. The scanner leaves such coins out when it picks the fleet's coins. Testnet prices can drift for hours and then recover, so the autopilot checks them every 15 minutes and rescans early if the coin list no longer fits.

### Real money

The app starts only in OBSERVE, PAPER or TESTNET mode, and it refuses to start when `EXCHANGE_API_KEY` or `EXCHANGE_API_SECRET` is set. The code also has a five-gate check meant for any future live mode: an explicit setting, API keys, at least 28 days and 100 trades of profitable paper results, a fresh admin sign-in and a typed confirmation.

## Quick start

You need Python 3.11 or 3.12, and [Ollama](https://ollama.com) for the AI debate. Without Ollama the dashboard runs, but START ALL will not start the fleet.

| Install | How |
| :--- | :--- |
| **Windows app** | Download the zip from the [latest release](https://github.com/ekanth14/Ziller/releases/latest), run `setup.bat`, then open `ZILLERS.exe`. It is not code-signed, so Windows may warn about it or block it; `start-in-browser.bat` works without it |
| **npm** (Windows, macOS, Linux) | `npm install -g https://github.com/ekanth14/Ziller/releases/download/v1.1.0/ekanth14-ziller-1.1.0.tgz`, then `zillers setup` and `zillers`. More in the [package notes](packaging/npm/README.md) |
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
| Sell what the fleet holds, then stop it and ZILLERS | `powershell -ExecutionPolicy Bypass -File scripts\zillers_stop.ps1` |
| Wait for your phone, needed for the [phone app](#phone-app). Starts by itself whenever you sign in to Windows | `powershell -ExecutionPolicy Bypass -File scripts\schedule_phone_link.ps1` |
| Back up the trading records every day at 20:30 | `powershell -ExecutionPolicy Bypass -File scripts\schedule_daily_backup.ps1` |

Restore steps are in the [runbook](docs/RUNBOOK.md).

### Phone app

![The ZILLERS phone app on four screens: starting with 13 of 30 checks done, trading on testnet with today's result, the account with a bar for each of the last seven days, and the question before stopping with a list of open trades](docs/images/screen-phone.webp)

An app for Android 13 or newer. Turn the steel wheel to **Paper** or **Testnet** and touch the fingerprint sensor: your PC opens ZILLERS if it is closed and runs START ALL. The marks around the wheel light up as the checks finish. The trades and amounts in the picture are made up.

**Set it up once**

1. Start the small program that waits for your phone. Windows then starts it whenever you sign in.

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\schedule_phone_link.ps1
   ```

2. Build the app. This needs [Android Studio](https://developer.android.com/studio), or the Android SDK and Java 17. Copy `dist\ZILLERS-phone.apk` to the phone and open it there. Android asks you to allow it.

   ```powershell
   powershell -ExecutionPolicy Bypass -File phone_app\build.ps1
   ```

3. On the **System** page press **PAIR PHONE**, enter your password and scan the code with the app. Both screens then show the same six digits. Compare them and confirm on the PC.

| You do | What happens |
| :--- | :--- |
| Turn to **Paper** or **Testnet** | ZILLERS opens if needed, tests everything and starts the fleet |
| Turn to **Off** | The app lists your open trades and says which ones will be sold. After your fingerprint the fleet sells them and stops |
| Touch **today's result** under the words | The account opens: its total since it began, a bar for each of the last seven days, Paper and Testnet apart, and the open trades. Touch a bar to see that day |
| Press **Use phone** in a sign-in box on the PC | Both screens show the same two digits, and your fingerprint signs you in |

The amounts are those of the P&L page, in rupees, or in dollars while the exchange rate is unknown. A day begins at midnight in India. While the app is open, it hears about every trade that closes within seconds. The value of open trades is only as fresh as the last message, so once that is a few minutes old, the app shows its time at the top.

You also see all this while ZILLERS is closed, as long as the PC is on. The open trades are then the ones ZILLERS left open. If Binance sells one of them at its stop-loss in the meantime, the app only knows after the next start.

**What it can't do:** use live trading, resume after an emergency halt, change settings or pair another phone. Your password still works everywhere, and it is needed for resuming, pairing and removing a phone.

**How it is protected**

- **Your fingerprint, every time.** The key that signs each command is made inside the phone's security hardware and can't leave it. The PC only knows the public half. Face unlock works too if Android rates it as equally secure.
- **Every command counts once**, for two minutes. ZILLERS checks it, not only the program that receives it.
- **No open port.** Phone and PC both connect outwards to [ntfy.sh](https://ntfy.sh), a free public message service. The messages are encrypted. The service sees a random channel name, the times and the internet addresses. It allows 250 messages a day. A start takes about 20. An app that stays open all day takes about 200, because it asks your PC less and less often. You can use your own ntfy server instead, see `ZILLERS_PHONE_RELAY` in the [settings](#settings).
- **Scanning the code** uses the scanner in Google Play services. [Google says](https://developers.google.com/ml-kit/vision/barcode-scanning/code-scanner) that the picture stays on the phone. It does collect [usage data](https://developers.google.com/ml-kit/android-data-disclosure), such as the phone model and how fast the scan was.
- **Lost your phone?** Press **REMOVE PHONE** on the System page. That blocks it at once.

Your PC has to be on and signed in to Windows. One phone can be paired at a time. The app is not part of the downloads, so you need the source code to build it. Help with problems is in the [runbook](docs/RUNBOOK.md#phone-app).

### ZILLERS Terminal

![ZILLERS Terminal: a command line above four panels with a Bitcoin chart, the order book, the biggest movers and a practice account](docs/images/screen-terminal.webp)

A separate Windows app for practising by hand, worked from the keyboard. It shares no code, records or settings with ZILLERS, and it runs while ZILLERS is off.

```powershell
powershell -ExecutionPolicy Bypass -File terminal_app\build.ps1
```

This installs it in `%USERPROFILE%\ZILLERS Terminal` and puts a shortcut on your desktop. Your practice account is kept in the `data` folder there, also when you build again.

| Type | You get |
| :--- | :--- |
| `BTC GP 4H` | A price chart, from 1 minute to 1 week |
| `ETH DES`, `BTC BOOK`, `BTC TAS`, `SOL HP` | Coin details, live order book, last trades, prices by day |
| `ETH COMP BTC` | Two coins compared over 90 days |
| `MOST`, `EQS CHG>5 VOL>10`, `W ADD SOL` | Biggest movers, a coin search, your watchlist |
| `ECO` | Dates of US interest rate decisions, inflation and jobs reports |
| `BTC BUY 50`, `BTC SELL ALL STOP 44000` | An order ticket. Press Enter again to send it |
| `PORT`, `BLTR`, `RESET 5000` | Your positions, your orders, a fresh start |

`F1` to `F4` pick a panel, `F5` makes it fill the window, and `HELP` lists every code.

**Orders** fill at the live Binance order book with a 0.1% fee. Limit and stop orders are filled from finished one-minute prices, including the minutes that passed while the app was closed.

**The sandbox:** the part that goes online and keeps your account runs in a Windows AppContainer, the sandbox of Microsoft Store apps. Windows blocks it from your files, from ZILLERS' keys and records, and from localhost. It opens no port and holds no keys. The app itself only allows three kinds of address: Binance's public prices, the Federal Reserve and FRED. If the sandbox can't start, the app doesn't start either.

To remove it, delete that folder and the shortcut.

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
| `NTFY_TOPIC` | none | Alerts through ntfy. Anyone who knows the topic can read them, so choose a long random one |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Address of Ollama |
| `OLLAMA_MODEL` | `qwen3:8b` | Local model |
| `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `CEREBRAS_API_KEY`, `NVIDIA_API_KEY`, `MISTRAL_API_KEY` | none | Optional free cloud models, tried before Ollama. See the [router guide](docs/LLM_ROUTER.md) |
| `ZILLERS_PHONE_RELAY` | `https://ntfy.sh` | Message service between the phone app and the PC. Can be your own ntfy server, with https. Pair the phone again after changing it |
| `ZILLERS_EXCLUDE_SYMBOLS` | none | Coins the fleet never trades, for example `BTCUSDT,ETHUSDT` |
| `ZILLERS_TRADE_PROFILE` | `SCALP` | `SCALP` aims for 0.5–1% within 4 hours. `SWING` aims for twice the stop within 12 hours |
| `ZILLERS_MAX_TRADES_PER_DAY` | `12` | New positions per day |
| `ZILLERS_EDGE_MAX_ORDER_PCT` | `0.33` | Ceiling for the larger orders of a strategy with a proven profit, as a share of the account. They also never exceed twice the normal limit. `0.05` keeps every order at the normal limit |
| `ZILLERS_LESSONS` | `1` | `0` turns learned lessons off |
| `ZILLERS_TESTNET_LESSON_SHRINK` | `1` | On testnet a lesson halves a trade. `0` makes it block the trade |
| `ZILLERS_DELISTING_FILTER` | `1` | `0` turns the delisting check off |
| `ZILLERS_MACRO_BLACKOUT` | off | `1` pauses new trades around major US data releases |

The 3% daily loss and 10% drawdown limits are fixed in the code and cannot be changed here. Set the port with `--port`.

## Under the hood

| Language | What it does here |
| :--- | :--- |
| **Python** | The app, bots, exchange and AI calls. Also the fallback when a native library is missing |
| **Rust** | The slow loops of the strategy search, with results identical to Python |
| **Kotlin** | The phone app |
| **C++** | Simulations: Monte Carlo drawdown, Hurst exponent, hidden Markov model |
| **OCaml** | A second version of the risk governor, compared with Python in the start-up self-test |
| **AnTT** (from Anthropic's Rattle) | Machine-checked proofs about models of the risk governor and of RiskBot, which decides fleet orders |

The native parts are optional. Build them with `python rust/build.py` and `python native/build.py`. The OCaml check covers the risk governor only. The proofs cover RiskBot too, and a test compares their model with the real RiskBot. They first found three gaps in RiskBot, which are now closed. Section 10.6 of the [architecture guide](docs/ALGORITHMS_AND_DECISION_ARCHITECTURE.md) explains them.

**Accounts.** Passwords are hashed with scrypt. Five failed sign-ins lock an account for up to 15 minutes. A paired phone can sign the admin in without the password. The server listens only on the computer it runs on, unless you start it with `--host`.

**Costs and Indian tax.** Backtests can apply fees, slippage and Indian crypto tax rules: 31.2% under Section 115BBH with no loss set-off, 1% TDS under Section 194S, and 18% GST on fees. The numbers are estimates, not tax advice.

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

There are about 1,850 tests. The phone app has 69 of its own, which run whenever you build it. One test scans your local reports and logs for pieces of the secrets in your `.env`. It can fail on harmless matches, such as a year or a common word.

## Documentation

| Guide | About |
| :--- | :--- |
| [Algorithms and decisions](docs/ALGORITHMS_AND_DECISION_ARCHITECTURE.md) | Every formula, strategy and risk rule |
| [Runbook](docs/RUNBOOK.md) | Daily operation, backups and restore |
| [Flow and funding](docs/FLOW_AND_DERIVATIVES.md) | The Flow page, what was measured, and what was left out |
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
