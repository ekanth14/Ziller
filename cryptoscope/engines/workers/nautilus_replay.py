"""NautilusTrader replay of a Lab strategy's position changes. Runs in work/environments/nautilus.

in.json : {"symbol": "BTCUSDT", "interval": "1h", "candles": [...], "fee_bps": 10, "notional": 10000,
           "buys": [signal bar open_time, ...], "sells": [...]}
out.json: Nautilus' own closed trades (fills from its matching engine, fees from the instrument's taker fee,
          cash-account bookkeeping), keyed by the signal bar so the app can compare them with the Lab's.

A signal bar is acted on when Nautilus delivers that bar (its close); the market order is filled by Nautilus'
matching engine on the prices it sees next, exactly as it would be in a Nautilus backtest of the strategy.
"""
import json
import sys
from decimal import Decimal

from nautilus_trader.backtest.engine import BacktestEngine, BacktestEngineConfig
from nautilus_trader.config import LoggingConfig
from nautilus_trader.model.currencies import USDT
from nautilus_trader.model.data import Bar, BarType
from nautilus_trader.model.enums import AccountType, CurrencyType, OmsType, OrderSide
from nautilus_trader.model.identifiers import InstrumentId, Symbol, TraderId, Venue
from nautilus_trader.model.instruments import CurrencyPair
from nautilus_trader.model.objects import Currency, Money, Price, Quantity
from nautilus_trader.trading.strategy import Strategy

STEP = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
SPEC = {"1m": "1-MINUTE", "5m": "5-MINUTE", "15m": "15-MINUTE", "1h": "1-HOUR", "4h": "4-HOUR", "1d": "1-DAY"}
NS = 1_000_000_000


def decimals(values):
    d = 0
    for v in values:
        s = repr(float(v))
        if "e-" in s:
            return 8
        if "." in s:
            d = max(d, len(s.split(".")[1].rstrip("0")))
    return min(max(d, 1), 8)


class Replay(Strategy):
    def __init__(self, instrument, bar_type, buys, sells, notional):
        super().__init__()
        self.instrument, self.bar_type = instrument, bar_type
        self.buys, self.sells, self.notional = buys, sells, notional
        self.signal_of = {}          # client order id -> signal bar open_time

    def on_start(self):
        self.subscribe_bars(self.bar_type)

    def on_bar(self, bar):
        signal = int(bar.ts_event // NS) - self.step
        flat = self.portfolio.is_flat(self.instrument.id)
        if signal in self.buys and flat:
            qty = self.instrument.make_qty(self.notional / float(bar.close))
            order = self.order_factory.market(self.instrument.id, OrderSide.BUY, qty)
            self.signal_of[order.client_order_id.value] = signal
            self.submit_order(order)
        elif signal in self.sells and not flat:
            self.close_all_positions(self.instrument.id)


def main():
    src, dst = sys.argv[1], sys.argv[2]
    cfg = json.load(open(src, encoding="utf-8"))
    sym, iv, c = cfg["symbol"].upper(), cfg["interval"], cfg["candles"]
    fee = Decimal(str(cfg.get("fee_bps", 10))) / Decimal(10000)
    venue = Venue("BINANCE")
    base_code = sym[:-4] if sym.endswith("USDT") else sym[:-3]
    base = Currency(base_code, 8, 0, base_code, CurrencyType.CRYPTO)
    Currency.register(base, overwrite=False)
    pp = decimals([x[k] for x in c[-300:] for k in ("open", "high", "low", "close")])
    sp = 6
    inst = CurrencyPair(
        instrument_id=InstrumentId(Symbol(sym), venue), raw_symbol=Symbol(sym), base_currency=base,
        quote_currency=USDT, price_precision=pp, size_precision=sp,
        price_increment=Price(10 ** -pp, pp), size_increment=Quantity(10 ** -sp, sp),
        ts_event=0, ts_init=0, maker_fee=fee, taker_fee=fee)
    engine = BacktestEngine(BacktestEngineConfig(trader_id=TraderId("ZILLERS-001"),
                                                 logging=LoggingConfig(log_level="ERROR")))
    engine.add_venue(venue=venue, oms_type=OmsType.NETTING, account_type=AccountType.CASH, base_currency=None,
                     starting_balances=[Money(10 * float(cfg.get("notional", 10_000)), USDT), Money(0, base)])
    engine.add_instrument(inst)
    bar_type = BarType.from_str(f"{inst.id}-{SPEC[iv]}-LAST-EXTERNAL")
    step = STEP[iv]
    bars = [Bar(bar_type, Price(x["open"], pp), Price(x["high"], pp), Price(x["low"], pp), Price(x["close"], pp),
                Quantity(max(float(x.get("volume", 0)), 0.0), sp), int((x["open_time"] + step) * NS),
                int((x["open_time"] + step) * NS)) for x in c]
    engine.add_data(bars)
    strat = Replay(inst, bar_type, {int(t) for t in cfg.get("buys", [])}, {int(t) for t in cfg.get("sells", [])},
                   float(cfg.get("notional", 10_000)))
    strat.step = step
    engine.add_strategy(strat)
    engine.run()

    # Round trips from Nautilus' own fill events (NETTING reuses one position id per instrument, so a closed round
    # trip is not a separate closed position): a BUY fill opens a trade, the next SELL fill closes it.
    fills = []
    for o in engine.cache.orders():
        for e in o.events:
            if type(e).__name__ == "OrderFilled":
                comm = e.commission
                amt = float(comm.as_double()) if comm is not None else 0.0
                px = float(e.last_px)
                fills.append({"ts": int(e.ts_event), "side": e.order_side.name, "px": px, "qty": float(e.last_qty),
                              "fee": amt if comm is None or comm.currency.code == "USDT" else amt * px,
                              "order": o.client_order_id.value})
    fills.sort(key=lambda f: f["ts"])
    trades, cur = [], None
    for f in fills:
        if f["side"] == "BUY":
            if cur is None:
                cur = {"signal": strat.signal_of.get(f["order"]), "cost": 0.0, "qty": 0.0, "fees": 0.0,
                       "opened": f["ts"] // NS, "proceeds": 0.0, "sold": 0.0}
            cur["cost"] += f["px"] * f["qty"]
            cur["qty"] += f["qty"]
            cur["fees"] += f["fee"]
        elif cur is not None:
            cur["proceeds"] += f["px"] * f["qty"]
            cur["sold"] += f["qty"]
            cur["fees"] += f["fee"]
            if cur["sold"] >= cur["qty"] - 1e-12:
                entry, exit_ = cur["cost"] / cur["qty"], cur["proceeds"] / cur["sold"]
                trades.append({"signal": cur["signal"], "entry": entry, "exit": exit_, "qty": cur["qty"],
                               "fees": cur["fees"], "net": (cur["proceeds"] - cur["cost"] - cur["fees"]) / cur["cost"],
                               "opened": cur["opened"], "closed": f["ts"] // NS})
                cur = None
    open_pos = [p for p in engine.cache.positions_open()]
    acct = engine.trader.generate_account_report(venue)
    orders = engine.cache.orders()
    statuses = {}
    for o in orders:
        statuses[o.status.name] = statuses.get(o.status.name, 0) + 1
    problems = [str(e)[:200] for o in orders for e in o.events
                if type(e).__name__ in ("OrderRejected", "OrderDenied")][:5]
    json.dump({"status": "OK", "nautilus": __import__("nautilus_trader").__version__, "bars": len(bars),
               "price_precision": pp, "trades": trades, "open_at_end": len(open_pos),
               "orders": len(orders), "order_status": statuses, "order_problems": problems,
               "final_balances": acct.tail(2).to_dict("records") if len(acct) else []},
              open(dst, "w", encoding="utf-8"), default=str)
    engine.dispose()


if __name__ == "__main__":
    main()
