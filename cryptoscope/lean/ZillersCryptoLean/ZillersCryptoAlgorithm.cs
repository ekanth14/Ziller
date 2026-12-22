/*
 * ZILLERS crypto -> QuantConnect LEAN cross-check (Apache-2.0 LEAN engine, built and run locally).
 *
 * Reads a job file (path in ZILLERS_LEAN_JOB) written by cryptoscope/desk/lean_crosscheck.py: one Binance spot
 * pair, a resolution (hour or daily) and the Strategy Lab's position changes for one strategy (each decided on a
 * bar's close). LEAN executes them with ITS OWN engine: Binance brokerage model (cash account), LEAN's
 * BinanceFeeModel, its market-order fill model and portfolio bookkeeping. Closed trades are written to the job's
 * output file so ZILLERS can compare them trade by trade with the Lab.
 * Paper research only: no brokerage connection or API key exists in this algorithm.
 */
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using Newtonsoft.Json;
using QuantConnect;
using QuantConnect.Algorithm;
using QuantConnect.Brokerages;
using QuantConnect.Data;
using QuantConnect.Orders;

namespace Zillers
{
    public class ZillersCryptoAlgorithm : QCAlgorithm
    {
        private class Job
        {
            public string symbol { get; set; }
            public string resolution { get; set; }      // "hour" or "daily"
            public string start { get; set; }           // yyyyMMdd
            public string end { get; set; }
            public decimal notional { get; set; }       // USDT per trade
            public string output { get; set; }
            public List<string> enter { get; set; }     // signal bar start times, "yyyyMMdd HH:mm" UTC
            public List<string> exit { get; set; }
        }

        private Job _job;
        private Symbol _symbol;
        private HashSet<DateTime> _enter, _exit;
        private readonly List<Dictionary<string, object>> _closed = new List<Dictionary<string, object>>();

        // the one open trade (the Lab is long-only and never overlaps trades)
        private bool _open;
        private string _signal;
        private DateTime _entryTime;
        private decimal _qty, _cost, _entryPrice, _equityBefore, _feesBefore;
        private bool _entryPending, _exitPending;

        private static DateTime Bar(string s) => DateTime.ParseExact(s, "yyyyMMdd HH:mm", CultureInfo.InvariantCulture);

        public override void Initialize()
        {
            _job = JsonConvert.DeserializeObject<Job>(File.ReadAllText(Environment.GetEnvironmentVariable("ZILLERS_LEAN_JOB")));
            SetTimeZone(TimeZones.Utc);
            SetStartDate(DateTime.ParseExact(_job.start, "yyyyMMdd", CultureInfo.InvariantCulture));
            SetEndDate(DateTime.ParseExact(_job.end, "yyyyMMdd", CultureInfo.InvariantCulture));
            SetAccountCurrency("USDT");
            SetCash(10000000);                                   // sized by notional; trades never overlap
            SetBrokerageModel(BrokerageName.Binance, AccountType.Cash);
            var res = _job.resolution == "daily" ? Resolution.Daily : Resolution.Hour;
            _symbol = AddCrypto(_job.symbol, res, Market.Binance, fillForward: false).Symbol;
            SetBenchmark(_symbol);
            _enter = new HashSet<DateTime>();
            _exit = new HashSet<DateTime>();
            foreach (var t in _job.enter) _enter.Add(Bar(t));
            foreach (var t in _job.exit) _exit.Add(Bar(t));
        }

        public override void OnData(Slice slice)
        {
            if (!slice.Bars.TryGetValue(_symbol, out var bar))
            {
                return;
            }
            // The Lab decides on this bar's close and fills at the next bar's open; LEAN's market order fills now at
            // the bar's close. On a 24/7 market the next open is the next trade after this close.
            if (!_open && !_entryPending && _enter.Contains(bar.Time))
            {
                var qty = Math.Round(_job.notional / bar.Close, 5, MidpointRounding.ToZero);
                if (qty <= 0) return;
                _signal = bar.Time.ToString("yyyyMMdd HH:mm");
                _equityBefore = Portfolio.TotalPortfolioValue;   // flat before every entry
                _feesBefore = Portfolio.TotalFees;
                _entryPending = true;                             // backtest market orders fill inside MarketOrder()
                MarketOrder(_symbol, qty, tag: "entry");
            }
            else if (_open && !_exitPending && _exit.Contains(bar.Time))
            {
                // sell what is held (a fee taken in the coin leaves less than bought), rounded down to the lot size
                var lot = Securities[_symbol].SymbolProperties.LotSize;
                var held = lot > 0 ? Math.Floor(Portfolio[_symbol].Quantity / lot) * lot : Portfolio[_symbol].Quantity;
                if (held > 0)
                {
                    _exitPending = true;
                    MarketOrder(_symbol, -held, tag: "exit");
                }
            }
        }

        public override void OnOrderEvent(OrderEvent e)
        {
            var tag = Transactions.GetOrderById(e.OrderId)?.Tag;    // orders are told apart by tag
            if (e.Status == OrderStatus.Invalid || e.Status == OrderStatus.Canceled)
            {
                Debug($"Order {e.OrderId} ({tag}) for signal {_signal} not executed: {e.Message}");
                if (tag == "entry") _entryPending = false;        // never block later signals
                if (tag == "exit") _exitPending = false;
                return;
            }
            if (e.Status != OrderStatus.Filled) return;
            if (tag == "entry")
            {
                _entryPending = false;
                _open = true;
                _entryTime = e.UtcTime;
                _qty = e.FillQuantity;
                _entryPrice = e.FillPrice;
                _cost = e.FillPrice * e.FillQuantity;
                return;
            }
            if (tag != "exit" || !_open) return;
            _exitPending = false;
            // Flat again: the trade's result is LEAN's own change in portfolio value (fees, fee-in-coin, rounding).
            var pnl = Portfolio.TotalPortfolioValue - _equityBefore;
            _closed.Add(new Dictionary<string, object>
            {
                ["signal"] = _signal,
                ["entry_time"] = _entryTime.ToString("yyyyMMdd HH:mm"),
                ["exit_time"] = e.UtcTime.ToString("yyyyMMdd HH:mm"),
                ["qty"] = _qty,
                ["entry"] = _entryPrice,
                ["exit"] = e.FillPrice,
                ["fees"] = Portfolio.TotalFees - _feesBefore,
                ["net"] = _cost > 0 ? pnl / _cost : 0m,
            });
            _open = false;
        }

        public override void OnEndOfAlgorithm()
        {
            var output = new Dictionary<string, object>
            {
                ["symbol"] = _job.symbol,
                ["trades"] = _closed,
                ["open_trade"] = _open ? _signal : null,
                ["final_equity"] = Portfolio.TotalPortfolioValue,
                ["fees"] = Portfolio.TotalFees,
            };
            File.WriteAllText(_job.output, JsonConvert.SerializeObject(output, Formatting.Indented));
        }
    }
}
