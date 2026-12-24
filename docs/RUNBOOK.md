# Autonomous Quantitative Fleet: Production Operations Runbook

**System**: Quantitative Fleet (`cryptoscope/`, repo `zien-crypto`)  
**Target Environments**: Windows Host / Ubuntu Linux Always-On VPS  
**Trading Modes**: Paper & Binance Spot Testnet ONLY (`LIVE_TRADING=false` strictly enforced)  
**Safety Invariant**: Zero secret printing in logs or terminal; deterministic 5-gate governor must never be bypassed.

---

## 1. System Architecture & Component Map

| Component | Responsibility | Standard Port / Endpoint | Health Check |
| --- | --- | --- | --- |
| **Dashboard** | Web observability UI & admin controls | `http://localhost:8900` | `GET /health`, `GET /ready` |
| **Orchestrator** | Multi-bot event bus (9 autonomous agents) | Background Daemon | Bus heartbeat event, `work/logs/testnet_7day_run.log` |
| **RiskBot** | Deterministic 5-gate exposure & circuit breaker | In-process | Peak drawdown (<10%), daily loss (<3%) |
| **Drift Monitor** | Live-vs-backtest slippage and fill sentinel | In-process | `reports/PHASE_7_DRIFT_REPORT.json` |
| **Local Model Cache** | Fast local debate & classifier serving | `http://localhost:11434` | `GET http://localhost:11434/api/tags` |
| **Phone link** | Waits for the paired phone (see Phone app) | Windows scheduled task, opens no port | `work/logs/phone_link.log` |
| **SQLite Backups** | Daily verified zip at 20:30 (see Daily local backup) | Windows scheduled task | `work/backups/daily/` |

---

## 2. Emergency Operational Commands

### 2.1 Emergency Kill Switch
To halt all order generation and cancel pending working orders:
- **Via Local Dashboard**: Click `[EMERGENCY KILL SWITCH]` on `http://localhost:8900/`.
- **Via CLI / Terminal**:
  ```bash
  python -m cryptoscope.execution.lifecycle --halt-flatten
  ```
- **Via Telegram**: Send `/kill` to the configured Telegram bot.  
  *Note*: Under Phase 1 & Phase 3 hardening, `/resume` via Telegram is **permanently disabled**. Resuming trading can ONLY occur via local dashboard with admin re-authentication.
- **Not via the phone app**: turning the wheel to Off sells what the fleet holds and stops it, but sets no halt, so the next start trades again.

**STOP is not the kill switch.** STOP on the System page, Off on the phone and `scripts\zillers_stop.ps1` sell everything the fleet holds first, which can take a minute. The System page then says how many trades were sold and names any that were not. If the testnet gave no clear answer about a sale, there is also an emergency halt: check that coin, then resume as in 2.2. A fleet that says nothing for 90 seconds is stopped anyway, and its trades stay in the books. The kill switch interrupts a sale that is under way, unless you choose HALT + FLATTEN.

### 2.2 Resuming Trading After a Halt
1. Navigate to `http://localhost:8900/admin`.
2. Inspect the latch status (`HALT_FLATTEN` or `DRAWDOWN_CIRCUIT`).
3. Verify exchange open orders are zero:
   ```bash
   python scripts/run_phase3_testnet_checks.py
   ```
4. Authenticate with admin credentials and click `[RESET EMERGENCY LATCH]`.

---

## 3. Incident Troubleshooting ("What to do when X breaks")

### Case A: Binance API Key Rejection (`-2015 Invalid API-key, IP, or permissions`)
- **Symptoms**: Orchestrator logs `BinanceAPIException: -2015`. Orders rejected.
- **Root Causes**:
  1. Testnet key expired (Binance Spot Testnet keys are cycled periodically).
  2. Trailing spaces, newlines, or quote characters in `.env`.
  3. Environment variable mismatch (`BINANCE_ENV="testnet"` vs `BINANCE_ENV="live"`).
- **Resolution**:
  1. Open `.env` and verify `BINANCE_TESTNET_API_KEY` and `BINANCE_TESTNET_API_SECRET`.
  2. Ensure no whitespace or quotes surround values.
  3. Test read-only authentication without printing keys:
     ```bash
     python -c "from cryptoscope.execution.binance_testnet import BinanceTestnetClient; c = BinanceTestnetClient(); print('Ping:', c.ping())"
     ```
  4. If invalid, obtain a fresh key from `https://testnet.binance.vision/` and update `.env`.

### Case B: Binance Rate Limit (`HTTP 429` / `HTTP 418 IP Ban`)
- **Symptoms**: Requests fail with status code 429; orchestrator enters exponential cooldown.
- **Root Causes**: Request weight exceeded 1200 weight/minute.
- **Resolution**:
  1. `BinanceTestnetClient._request` automatically latches `retry_after_monotonic`. Do NOT restart the bot repeatedly (restarting resets the client-side cooldown and risks an IP ban).
  2. Verify the cooldown in `work/logs/testnet_7day_run.log`.
  3. Once cooldown expires, the client resumes normal requests automatically.

### Case C: SQLite Database Locked / WAL Corruption
- **Symptoms**: `sqlite3.OperationalError: database is locked` in `work/runtime/*.db`.
- **Resolution**:
  1. Check for zombie background processes accessing the DB:
     ```powershell
     Get-Process python | Select-Object Id, ProcessName, StartTime
     ```
  2. Verify WAL mode is intact:
     ```bash
     python -c "import sqlite3; con = sqlite3.connect('work/runtime/orders.db'); print(con.execute('PRAGMA journal_mode;').fetchone())"
     ```
  3. If corrupted, restore from the latest verified backup in `work/backups/daily/` (see Daily local backup).

### Case D: Telegram Unauthorized Access / Spam Messages
- **Symptoms**: Bot receives messages from unknown user or group chat.
- **Resolution**:
  - `cryptoscope/telegram/gateway.py` strictly whitelists BOTH `TELEGRAM_OWNER_ID` and `TELEGRAM_CHAT_ID`. Unauthorized users receive zero response and commands are dropped.
  - If the bot was accidentally added to a public group:
    1. Open Telegram, open the group settings, and remove the bot.
    2. In `.env`, ensure `TELEGRAM_CHAT_ID` matches your private user ID.

### Case E: Ollama / Local Model Timeout or Unreachable
- **Symptoms**: Consensus debate logs `TimeoutError: Deadline exceeded (35s)` or HTTP connection refused.
- **Resolution**:
  1. Verify Ollama is running:
     ```powershell
     curl http://localhost:11434/api/tags
     ```
  2. If down, restart Ollama:
     ```powershell
     ollama serve
     ```
  3. Deterministic safety guarantee: When the model times out, the system fails closed (`STAND_ASIDE`), meaning zero trades are placed without consensus.

### Case F: Live Drift Pause Engaged (`DRIFT_PAUSE`)
- **Symptoms**: Telegram alert: `🚨 [DRIFT PAUSE ENGAGED]`. New entry orders blocked.
- **Root Causes**: Slippage drift > 15 bps, fill rate < 85%, or win rate < 25%.
- **Resolution**:
  1. Review drift diagnostics:
     ```bash
     python -c "from cryptoscope.research.multi_coin.drift_monitor import LiveDriftMonitor; m = LiveDriftMonitor(); print(m.evaluate_drift())"
     ```
  2. If exchange orderbook depth has temporarily collapsed, pause trading until spread normalizes.
  3. Clear pause from dashboard or via `m.clear_pause()`.

### Case G: Fleet Halted by the Exchange Check (`Exchange protection mismatch`)
- **Symptoms**: TESTNET buys nothing and sells nothing at its targets. The System page shows `HALTED`.
- **Meaning**: Once a minute the fleet compares every open trade with its stop order at the exchange. One did not match: the order is missing and could not be replaced, or it covers another amount.
- **Resolution**:
  1. Find the coin in the newest `work/logs/fleet-*.log`: `Exchange protection of <coin> does not match`.
  2. Look at the time on the Live page (`all trading is halted since ...`). The check repeats every minute, and each new mismatch updates that time. If it stays the same while the fleet runs, everything matches again.
  3. Press RESUME on the System page and enter your password. The stop orders at the exchange stay active during a halt.
- **Known false alarm, fixed on 2026-12-24**: a sale at the same moment as this check halted the fleet. A fleet that was started earlier can still do it.

---

## 4. Deployment Notes for Always-On Machine

### 4.1 Windows Host (Task Scheduler Setup)
To ensure the autonomous fleet starts automatically upon machine reboot:
1. Open PowerShell as Administrator.
2. Create an auto-restart scheduled task:
   ```powershell
   $Action = New-ScheduledTaskAction -Execute "python.exe" -Argument "-u -m cryptoscope.orchestrator --mode TESTNET --symbols BTCUSDT ETHUSDT SOLUSDT" -WorkingDirectory "C:\Users\Ekanth's laptop\Desktop\my projects\zien-crypto"
   $Trigger = New-ScheduledTaskTrigger -AtStartup
   $Principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
   $Settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) -ExecutionTimeLimit (New-TimeSpan -Days 30)
   Register-ScheduledTask -TaskName "ZillersAutonomousFleet" -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings
   ```

### 4.2 Linux VPS (`systemd` Unit Setup)
Create `/etc/systemd/system/zillers-fleet.service`:
```ini
[Unit]
Description=Zillers Quantitative Trading Fleet
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/zien-crypto
ExecStart=/opt/zien-crypto/venv/bin/python -u -m cryptoscope.orchestrator --mode TESTNET --symbols BTCUSDT ETHUSDT SOLUSDT
Restart=always
RestartSec=10
EnvironmentFile=/opt/zien-crypto/.env
StandardOutput=append:/opt/zien-crypto/work/logs/testnet_7day_run.log
StandardError=append:/opt/zien-crypto/work/logs/testnet_7day_run.log

[Install]
WantedBy=multi-user.target
```
Enable and start the service:
```bash
sudo systemctl daemon-reload
sudo systemctl enable zillers-fleet
sudo systemctl start zillers-fleet
```

---

## 5. Accountant Trade Ledger Export Protocol

At month-end or fiscal year-end:
1. Run the trade ledger export utility:
   ```bash
   python scripts/run_phase7_operations_and_ledger.py --export-ledger
   ```
2. The sanitized CSV is written to `reports/ACCOUNTANT_TRADE_LEDGER.csv`.
3. Verify that the top line includes the statutory non-tax-advice disclaimer.
4. Transfer `reports/ACCOUNTANT_TRADE_LEDGER.csv` to your Chartered Accountant / CPA.

## Phone app

The app in `phone_app/` starts and stops ZILLERS, shows the profit and loss and signs the admin in. The Windows task `ZILLERS phone link` runs `scripts/phone_link.py` from the moment you sign in to Windows. That program waits for the phone, opens `dist\ZILLERS.exe` for a start if needed, and passes each command to the dashboard, which checks it itself. While ZILLERS is closed, it reads the results and the open trades from `work/runtime`, changes nothing there, and asks the same public services as the dashboard for prices and the exchange rate. Without a paired phone it contacts nobody.

* **Set it up or repair it:** `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\schedule_phone_link.ps1`. Add `-Remove` to take the task away.
* **After updating ZILLERS, run the same command again.** The program keeps its old code until it is restarted.
* **It keeps waiting** after `scripts\zillers_stop.ps1`, so the phone can start ZILLERS again.
* **Lost phone:** System page, **REMOVE PHONE**, admin password. From that moment every command from it is refused. Until then a finder still needs your fingerprint.
* **Update the app:** run `phone_app\build.ps1` again and open the new `dist\ZILLERS-phone.apk` on the phone. Android only accepts it if it is signed with the same key, `.android\debug.keystore` in your user folder. With another key, remove the old app, install the new one and pair again.
* **Pair again** after changing the fingerprints on the phone, after moving to another PC, after restoring an old backup and after changing `ZILLERS_PHONE_RELAY`.
* **Records:** `work/logs/phone_link.log` says what the program did. Every start, stop and sign-in by phone is in the table `auth_events` of `work/runtime/users.db`. The secret for the messages is in `work/runtime/phone_link.key`; only your Windows account can read it, and the daily backup leaves it out.

| The app says | What it means |
| --- | --- |
| No answer | The PC is off, asleep, offline or signed out of Windows, or the program does not run. The Phone panel on the System page says so if it does not |
| as of, with a time | Nothing is wrong. The app has been open for a while and asks the PC only every few minutes. Touch today's result to ask now |
| Left open, in the account | ZILLERS is closed, and these are the trades it left open. If Binance has sold a testnet one at its stop-loss since then, the next start books it |
| No connection, the message service is busy | Too many messages for the moment, or the 250 of the day are used up. They count per internet address, so other ntfy users on the same Wi-Fi count too |
| ZILLERS did not open on the PC | Open `dist\ZILLERS.exe` by hand and read what it says |
| Not started, with the name of a check | A critical check of START ALL failed. The report on the System page has the details |
| Halted | The emergency halt is on. Resume on the PC with your password (2.2) |
| The fingerprints on this phone have changed, so its key is void | Android made the key unusable, as it should. Pair the phone again |
| Google's scanner is not ready yet | Google Play services is still loading it. Try again in a minute |

---

## Daily local backup

The Windows task `ZILLERS daily backup` runs `scripts/daily_backup.py` every day at 20:30, or at the next sign-in if the PC was off. It zips the live databases and record files of `work/runtime` into `work/backups/daily` and unpacks the zip again to prove it restores. Old zips are never deleted (about 8.5 MB a day in December 2026).

* Last result: `work/backups/daily/last_result.json`; all results: `history.jsonl` next to it. A failure is also sent to the configured Telegram/ntfy channel.
* Restore: stop ZILLERS, keep a copy of the current files, delete the `-wal` and `-shm` files next to each database you replace, then copy the files from the zip back to the same paths.
* Set the task up again, or change the time: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\schedule_daily_backup.ps1 -At 20:30`.
* The zips are on the same disk as the originals and hold the login database, so copy them to another drive only if it is private.
