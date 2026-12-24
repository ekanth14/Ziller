This release adds a **phone app**, checks open trades every 3 seconds, and makes **STOP sell everything** the fleet holds.

> Experimental software for education and personal research, not financial advice. It trades on paper or on the Binance testnet only.

## New

- **Phone app for Android 13+** (`ZILLERS-phone.apk`, app version 1.3). Turn the wheel to start ZILLERS in Paper or Testnet, or to stop it, each time with your fingerprint. It shows profit and loss, also while ZILLERS is closed, and signs you in on the PC instead of the password. It cannot use LIVE, resume after an emergency halt or change settings. Messages pass encrypted through the public service ntfy.sh.
- **Faster selling:** open trades are checked against the current price every 3 seconds. In a replay of past buys the worst loss shrank from 2.02% to 1.32% before fees. The average per trade did not change, and fewer trades ended in profit (28% instead of 33%). It limits large losses; it does not make the strategy profitable.
- **Last price check:** a buy is skipped when the price moved away while the AI was thinking. The System page shows how long each step takes.
- **More coins:** up to 100 instead of 25. BTC, ETH and SOL are no longer left out (`ZILLERS_EXCLUDE_SYMBOLS` keeps coins out).
- **RiskBot proofs:** machine-checked with Rattle and compared with the real code.

## Changed behaviour

- **Stopping sells.** STOP on the PC or the phone, the Stop ZILLERS script, closing the window with Yes and HALT+FLATTEN sell the open trades for USDT first. A crash or a plain HALT keeps them. Selling on the Binance testnet has only been tested against a simulated exchange so far, so check that nothing is left open after your first Testnet stop.
- **No entry without a current price.**

## Fixed

- The daily loss limit on TESTNET was worked out from the paper account's size, so it could not trip. It is now a share of the fund really traded.
- Three gaps in RiskBot's limits are closed.
- Timed sales no longer count towards the pause after three stop-losses.
- A sale during the exchange check could halt the TESTNET fleet.
- On TESTNET only coins whose testnet price matches the real one are picked.

## Install

You need [Ollama](https://ollama.com) with `ollama pull qwen3:8b` for the AI debate. The dashboard runs without it, but START ALL does not.

**Windows:** download `zillers-1.2.0-windows.zip` below and unpack it. Install [Python 3.12](https://www.python.org/downloads/), run `setup.bat`, fill in the two admin settings, then open `ZILLERS.exe`. The app is not code-signed, so Windows may warn about it or block it. If it does, use `start-in-browser.bat`.

**npm (Windows, macOS, Linux):** needs Node.js 20+ and Python 3.11 or 3.12.

```bash
npm install -g https://github.com/ekanth14/Ziller/releases/download/v1.2.0/ekanth14-ziller-1.2.0.tgz
zillers setup
```

**Docker:** `ghcr.io/ekanth14/ziller:1.2.0`. The [README](https://github.com/ekanth14/Ziller#docker) has the command. RESUME after an emergency halt is refused in Docker, so use another install for the trading fleet.

**Phone app:** needs ZILLERS on a Windows PC (the download above or from source, not Docker).

1. In the ZILLERS folder run `powershell -ExecutionPolicy Bypass -File scripts\schedule_phone_link.ps1`.
2. Download `ZILLERS-phone.apk` on the phone, open it and allow the install. It is not from Google Play and is signed with the developer's own key, so Android may warn.
3. On the System page press PAIR PHONE and scan the code.

With the npm install the phone can stop and start the fleet while the dashboard runs, but it cannot open ZILLERS when it is closed.

## Update from 1.1.0

Close open positions and stop ZILLERS first: nothing checks a paper stop while it is off.

- **Windows:** unpack 1.2.0 into a new folder. Copy `.env`, `work` and `data` from the old folder into it, then run `setup.bat`. Keep the old folder until you have checked the new one.
- **npm:** run the two commands above. Your settings and records are kept.
- **Docker:** pull `ghcr.io/ekanth14/ziller:1.2.0`, remove the old container and start a new one with the same volumes.

`SHA256SUMS.txt` lists the checksums. Every change is in [CHANGES.md](https://github.com/ekanth14/Ziller/blob/v1.2.0/CHANGES.md).
