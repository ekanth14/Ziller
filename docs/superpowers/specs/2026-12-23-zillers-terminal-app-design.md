# ZILLERS Terminal: a separate, sandboxed desktop app (2026-12-23)

## What was asked

> i meant build an entire sepratre app which doesnt run on local host and has as seprate sandbox it runs and make the
> application how bloomberg terminal runs

## Goals

* One Windows program with its own window, desktop shortcut and records. No web server, no open port, no browser page.
* The part that talks to the internet runs in a sandbox that Windows enforces.
* Works like a Bloomberg Terminal: a command line, short function codes, four panels, everything by keyboard.
* Trading by hand with practice money at live Binance prices.
* Works while ZILLERS is off, and never touches it: no shared code, records, settings or keys.

## Not goals

* No real or TESTNET orders. There is no code that signs a request, and the sandbox cannot read a key.
* No bots and no AI models in this version. This is the builder's call: the operator did not answer that question. Bots
  can be added later as another client of the practice account.
* Not a copy of Bloomberg's name, logo, screens or paid data.

## Approaches

| Way | For | Against |
|---|---|---|
| **A. Window + engine in an AppContainer (chosen)** | Windows blocks files, keys and localhost; tools already installed | Two processes to manage |
| B. Second copy of ZILLERS on another port | Least work | Is localhost; 45 files point to the same records folder |
| C. New native app in Rust or .NET | Smallest program | New toolkits to download, every screen redrawn, no safer than A |

Tested on 2026-12-23 in a throwaway folder, the same program outside / inside the container: read a project file
ok / blocked, read the trading journal ok / blocked, list the home folder ok / blocked, connect to localhost
ok / blocked, live Binance prices ok / ok. A process in the container may still open a port, but nothing outside can use
it; the engine opens none. The window ran with 0 listening ports and its page had no network.

## How it is built

```
ZILLERS Terminal.exe ── window (WebView2)          no network: the page's own policy forbids every request
        │  two private pipes, one JSON message per line
        └── engine (AppContainer, internetClient only)
               ├── market data: public endpoints, no key, a fixed list of hosts
               └── practice account: its own SQLite file, the only folder it may write
```

* `terminal_app/` in this repo, with its own tests. It imports nothing from `cryptoscope` (a test checks this).
* The engine uses the Python standard library only.
* If the sandbox cannot start, the app says so and stops. It never falls back to running without it.
* The engine ends with the window, so nothing stays behind.
* Request budget: Binance allows 6,000 weight a minute. All coins at once cost 1.9 MB and about 80 weight, so that list is
  shared by every panel and refreshed at most every 15 s. An order book costs 5 and is refreshed every 2 s while shown.

## Practice account

* Starting cash is chosen by the operator (10,000 USDT until changed). `RESET` asks first and keeps the old records.
* Spot, long only. Market orders walk the live order book, so a large order gets a worse price. Fee 0.1 % per side.
* Limit and stop orders fill from 1-minute candles that began after the order, so closing the app loses no fill.
* Waiting orders reserve their cash or coins. The same cash can never be spent twice.

## Screen

* Four panels, one active. A code opens in the active panel: `BTC GP`, `ETH BOOK`, `MOST`, `PORT`.
* `F1`-`F4` pick a panel, `F5` makes it fill the window, `Enter` runs, `Esc` clears, `Up` repeats, `HELP` lists every code.
* Codes: `GP` chart, `DES` coin details, `BOOK` order book, `TAS` trades, `HP` price history, `MOST` movers, `EQS` screener,
  `W` watchlist, `COMP` compare, `ECO` calendar, `BUY` / `SELL` tickets, `BLTR` orders, `PORT` positions, `RESET`, `HELP`.
* An order always shows a ticket with price, fee and total first. Only a second `Enter` sends it.
* The command line always shows `Practice money`, `Real prices, no real orders`, and old prices are marked as old.

## Done when

* Tests cover the account, the commands and the sandbox, and each rule was broken once to see a test fail.
* The built program is started from its shortcut: 0 listening ports, engine inside the container, a trade by hand works,
  and closing the window ends every process.
