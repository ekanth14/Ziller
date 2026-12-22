"""The quant catalog: algorithms, strategies, formulas, HFT techniques & requirements and quant analytics found in
the literature and open-source tools, each mapped to where it lives in ZILLERS - or why it does not.

Status
  existing  was already in ZILLERS before this review (file given)
  added     implemented in this review, 2026-11-23, or since (file given)
  no        not implemented here, with the reason (usually: needs shorting / futures, co-location, or the
            measured costs make it a guaranteed loss for a retail spot account)
Run `python -m cryptoscope.research.catalog` to regenerate docs/QUANT_CATALOG.md.

Main sources: Kakushadze & Serur, 151 Trading Strategies (2018, SSRN 3247865); López de Prado, Advances in
Financial Machine Learning (2018); Cartea, Jaimungal & Penalva, Algorithmic and High-Frequency Trading (2015);
Hasbrouck, Empirical Market Microstructure (2007); Aldridge, High-Frequency Trading (2013); Bacry, Mastromatteo &
Muzy, Hawkes processes in finance (arXiv 1502.04592); Almgren & Chriss (2001); Avellaneda & Stoikov (2008);
Cont, Kukanov & Stoikov (2014); Corwin & Schultz (2012); Abdi & Ranaldo (2017); Amihud (2002); Kyle (1985);
Roll (1984); Lo (2002); Lo & MacKinlay (1988); Bailey & López de Prado (2012, 2014); QuantStats; TA-Lib /
pandas-ta-classic; Aquilina, Budish & O'Neill, BIS WP 955 (latency arbitrage); arXiv 2006.08682 (latency and
order-book-imbalance strategies); freqtrade, backtesting.py, vectorbt, QuantConnect LEAN, nautilus_trader.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[2]
SL, FX, MX, LV = "cryptoscope/desk/strategy_lab.py", "core/quant/formulas_extra.py", "core/quant/metrics_extra.py", "core/quant/levels/"
MS, VA = "cryptoscope/quant/microstructure.py", "core/quant/validation.py"

# (name, formula or idea, source, status, where / reason)
Entry = Tuple[str, str, str, str, str]

ALGORITHMS: List[Entry] = [
    ("EMA / SMA recursive filters", "EMA_t = a x_t + (1-a) EMA_{t-1}, a = 2/(n+1)", "standard", "existing", SL),
    ("Kalman filter (time-varying hedge ratio)", "random-walk state on (beta, alpha); predict/update each bar", "Chan 2013", "added", FX),
    ("Statistical jump model (Viterbi DP)", "k-means on features + switching penalty lambda", "Nystrup et al.; Shu, Yu & Mulvey 2024", "existing", "core/quant/jump_model.py"),
    ("Hidden Markov regime detection", "Gaussian HMM on returns", "Hamilton 1989", "existing", LV + "level10_research.py"),
    ("GARCH(1,1) estimation and forecast", "s2_t = w + a r2_{t-1} + b s2_{t-1}", "Bollerslev 1986", "existing", LV + "level5_timeseries.py"),
    ("Gradient-boosting meta-labeling", "LightGBM predicts whether a primary signal's trade hits target first", "López de Prado 2018 ch. 3", "existing", "core/quant/meta_ml.py"),
    ("Triple-barrier labeling", "first of upper / lower / time barrier", "López de Prado 2018 ch. 3", "existing", VA),
    ("Combinatorial purged cross-validation", "purge + embargo between train / test groups", "López de Prado 2018 ch. 12", "existing", VA),
    ("Walk-forward analysis", "rolling train / test windows, efficiency ratio", "Pardo 2008", "existing", LV + "level10_research.py"),
    ("Deflated Sharpe ratio", "PSR against the expected max Sharpe of N trials", "Bailey & López de Prado 2014", "existing", VA),
    ("Probability of backtest overfitting (CSCV)", "rank logits of in- vs out-of-sample winners", "Bailey et al. 2017", "existing", VA),
    ("Benjamini-Hochberg false discovery rate", "q_i = p_(i) m / i, monotone", "Benjamini & Hochberg 1995", "existing", LV + "level2_stats.py"),
    ("Bonferroni correction", "alpha / m", "standard", "existing", LV + "level2_stats.py"),
    ("Permutation test of timing", "strategy exposure vs the same exposure at random, 1,000 shuffles", "White 2000 (reality check idea)", "existing", "cryptoscope/desk/engine.py"),
    ("Fractional differentiation", "weights w_k = -w_{k-1} (d - k + 1) / k", "Hosking 1981; López de Prado 2018", "existing", MX),
    ("PCA factor extraction", "eigen-decomposition of the covariance", "standard", "existing", LV + "level3_linalg.py"),
    ("Ledoit-Wolf covariance shrinkage", "shrink the sample covariance to a target", "Ledoit & Wolf 2004", "existing", LV + "level3_linalg.py"),
    ("Markowitz mean-variance optimisation", "max w'mu - g/2 w'Sw", "Markowitz 1952", "existing", LV + "level4_opt.py"),
    ("Minimum-variance portfolio", "w = S^-1 1 / (1'S^-1 1)", "standard", "existing", LV + "level4_opt.py"),
    ("Inverse-volatility / risk parity weighting", "w_i ~ 1 / sigma_i", "Maillard, Roncalli & Teiletche 2010", "existing", "cryptoscope/desk/rotation.py"),
    ("Hierarchical risk parity", "tree clustering + quasi-diagonalisation + recursive bisection", "López de Prado 2016", "added", FX),
    ("Black-Litterman portfolio construction", "mu_BL = [(tS)^-1 + P'O^-1 P]^-1 [(tS)^-1 pi + P'O^-1 Q], pi = d S w_mkt",
     "Black & Litterman 1992; He & Litterman 1999; github.com/aardisaputra/uchicago_case3", "added",
     "core/quant/black_litterman.py (rotation weighting 'Black-Litterman')"),
    ("Kelly criterion (discrete / continuous)", "f* = (bp - q)/b; f* = mu / s2", "Kelly 1956; Thorp", "existing", LV + "level8_risk.py"),
    ("Volatility targeting", "exposure = target vol / realised vol, capped", "Moreira & Muir 2017", "added", FX),
    ("Engle-Granger cointegration", "OLS hedge ratio + ADF on the residual", "Engle & Granger 1987", "existing", "cryptoscope/quant/stat_arb.py"),
    ("Augmented Dickey-Fuller test", "unit-root regression", "Dickey & Fuller 1979", "existing", "cryptoscope/quant/stat_arb.py"),
    ("Ornstein-Uhlenbeck fit and half-life", "dx = theta(mu - x)dt + s dW; half-life = ln2 / theta", "Uhlenbeck & Ornstein 1930", "existing", LV + "level5_timeseries.py"),
    ("Hurst exponent", "std(p_{t+k} - p_t) ~ k^H", "Hurst 1951", "added", FX),
    ("Lo-MacKinlay variance ratio test", "VR(q) with heteroskedasticity-robust z", "Lo & MacKinlay 1988", "added", FX),
    ("Black-Scholes, Greeks, implied volatility", "closed form + Newton solve", "Black & Scholes 1973", "existing", LV + "level7_derivatives.py"),
    ("Almgren-Chriss optimal execution", "x_k = X sinh(k(T-t_k))/sinh(kT)", "Almgren & Chriss 2001", "added", MS),
    ("Avellaneda-Stoikov market making", "reservation price s - q g s2 (T-t); spread g s2 (T-t) + 2/g ln(1+g/k)", "Avellaneda & Stoikov 2008", "existing", LV + "level9_microstructure.py"),
    ("TWAP / VWAP execution", "equal slices / volume-weighted slices", "standard", "existing", LV + "level9_microstructure.py"),
    ("Percentage-of-volume (POV) execution", "trade p x market volume each interval", "standard", "added", MS),
    ("Implementation shortfall", "decision price vs average fill + opportunity cost", "Perold 1988", "existing", LV + "level9_microstructure.py"),
    ("VPIN (volume-synchronised informed trading)", "|buy - sell| / volume over volume buckets", "Easley, López de Prado & O'Hara 2012", "existing", "cryptoscope/quant/flow_risk.py"),
    ("CUSUM event filter", "sample when cumulative drift exceeds h", "López de Prado 2018 ch. 2", "added", FX),
    ("Dollar / volume bars", "a bar per fixed traded value", "López de Prado 2018 ch. 2", "added", FX),
    ("Bayesian updating", "posterior ~ likelihood x prior", "standard", "existing", LV + "level1_prob.py"),
    ("OLS regression and diagnostics", "beta = (X'X)^-1 X'y", "standard", "existing", LV + "level2_stats.py"),
    ("Alpha158 feature set", "rolling price / volume features", "Microsoft Qlib", "existing", "core/quant/factors/alpha158.py"),
    ("Cross-sectional momentum ranking", "rank coins by past returns, hold top k", "Liu, Tsyvinski & Wu 2022", "existing", "cryptoscope/desk/rotation.py"),
    ("Monte Carlo GBM simulation", "S_t = S_0 exp((mu - s2/2)t + s W_t)", "standard", "existing", LV + "level6_stoch.py"),
    ("Gambler's ruin probability", "ruin probability for a biased walk", "standard", "existing", LV + "level6_stoch.py"),
    ("LLM rule translation (strategy discovery)", "paper / repo summary -> whitelisted rule spec", "ZILLERS", "existing", "cryptoscope/desk/strategy_discovery.py"),
    ("Random rule generator", "combinatorial rule search, counted as DSR trials", "ZILLERS", "existing", "cryptoscope/desk/strategy_discovery.py"),
    ("Lookahead analysis (truncation test)", "decisions must not change when the future is cut", "freqtrade", "added", "cryptoscope/desk/bias_check.py"),
    ("Recursive / startup analysis", "positions must agree from later start points", "freqtrade", "added", "cryptoscope/desk/bias_check.py"),
    ("Vectorised parameter sweep", "all grid cells backtested as one matrix", "vectorbt; backtesting.py", "added", "cryptoscope/desk/param_map.py"),
    ("L2 order-book walk", "fill = volume-weighted price across levels", "nautilus_trader", "added", "cryptoscope/execution/fill_model.py"),
    ("Online lesson learning with retirement", "per-context t-tests + BH-FDR + out-of-sample check + decay", "ZILLERS learning agent", "added", "cryptoscope/learning/lessons.py"),
    ("Hawkes process estimation", "self-exciting order arrivals (MLE of mu, alpha, beta)", "Bacry et al. 2015", "no", "needs a long tick stream; trade burstiness is measured instead (" + MS + ")"),
    ("Deep reinforcement learning (DQN / PPO)", "policy learned from simulated trading", "various", "no", "very data-hungry and prone to overfitting; nothing would pass the gate on this data"),
    ("LSTM / Transformer forecasting", "sequence models on prices", "various", "existing", "THX-02 / Laya classifiers via the model sidecar (india/crypto sidecar)"),
    ("Particle filter", "sequential Monte Carlo for latent states", "Gordon et al. 1993", "no", "the Kalman filter covers the linear-Gaussian cases used here"),
    ("Dynamic time warping pattern matching", "nearest historical shape", "Berndt & Clifford 1994", "no", "pattern rules are tested directly as Lab candidates instead"),
]

STRATEGIES: List[Entry] = []          # filled below from the Strategy Lab itself, plus strategies that are not candidates

_EXTRA_STRATEGIES: List[Entry] = [
    ("Cross-sectional momentum rotation", "hold the top k of the most liquid coins by 7-28 day returns, weekly", "Liu, Tsyvinski & Wu 2022", "existing", "cryptoscope/desk/rotation.py"),
    ("Grid bot", "buy / sell orders on a price grid", "common retail strategy", "existing", "cryptoscope/desk/paperbots.py"),
    ("DCA bot", "fixed-amount buys on a schedule", "common retail strategy", "existing", "cryptoscope/desk/paperbots.py"),
    ("Pairs trading (cointegrated coins)", "trade the z-score of a cointegrated spread", "Gatev, Goetzmann & Rouwenhorst 2006", "existing", "cryptoscope/quant/stat_arb.py (analysis; a spot-only account cannot short the leg)"),
    ("Meta-labeled primary strategy", "take only entries the ML filter approves", "López de Prado 2018", "existing", "core/quant/meta_ml.py"),
    ("Funding-rate carry", "long spot / short perpetual to earn funding", "151 Trading Strategies sec. 18", "added", "cryptoscope/derivatives/funding.py + carry.py: five-exchange board after order-book costs, paper trades only; real trading stays spot"),
    ("Cash-and-carry basis", "long spot, short dated future", "151 Trading Strategies", "no", "needs futures"),
    ("Triangular arbitrage", "BTC->ETH->USDT->BTC price loop", "standard", "no", "3 taker fees (0.30 %) exceed the loop's typical mispricing; latency 200 ms"),
    ("Cross-exchange arbitrage", "buy cheap venue, sell dear venue", "standard", "no", "transfer times and fees; latency rank decides (BIS WP 955)"),
    ("Passive market making", "quote both sides, earn the spread", "Avellaneda & Stoikov 2008", "no", "1-tick spreads vs 0.10 % maker fee: measured in the Lab's microstructure panel"),
    ("Short-selling momentum crash hedge", "short losers", "Daniel & Moskowitz 2016", "no", "spot only, no shorting"),
    ("Volatility risk premium (options)", "sell implied over realised volatility", "151 Trading Strategies", "no", "no options trading"),
    ("Liquidation-cascade fade", "buy after forced liquidations", "crypto practice", "no", "liquidation levels are estimated on the Flow page (derivatives/liquidity.py); on ETH, PEPE and STRK the price was not drawn to them more than chance"),
    ("News / sentiment event trading", "trade on headline sentiment", "various", "no", "headline latency is seconds-to-minutes behind; no edge after fees measured here"),
]

FORMULAS: List[Entry] = [
    ("Sharpe ratio", "mean / sd x sqrt(ppy)", "Sharpe 1966", "existing", SL),
    ("Sortino ratio", "mean / downside deviation (all periods)", "Sortino & Price 1994", "existing", MX),
    ("Calmar ratio", "CAGR / |max drawdown|", "Young 1991", "existing", MX),
    ("Omega ratio", "sum of gains over threshold / sum of losses", "Keating & Shadwick 2002", "existing", MX),
    ("Ulcer index", "sqrt(mean(drawdown^2))", "Martin 1987", "existing", MX),
    ("Ulcer performance index", "excess return / Ulcer", "Martin 1987", "existing", MX),
    ("Tail ratio", "95th percentile / |5th percentile|", "QuantStats", "existing", MX),
    ("Gain-to-pain ratio", "sum(returns) / |sum(losses)|", "Schwager", "existing", MX),
    ("System quality number (SQN)", "sqrt(min(N,100)) mean(R) / sd(R)", "Van Tharp", "existing", MX),
    ("K-ratio", "slope / (se(slope) sqrt(n)) of log equity", "Kestner 2003", "existing", MX),
    ("Probabilistic Sharpe ratio", "P(SR > SR*) with skew and kurtosis", "Bailey & López de Prado 2012", "existing", MX),
    ("Minimum track record length", "observations needed for PSR >= confidence", "Bailey & López de Prado 2012", "existing", MX),
    ("Deflated Sharpe ratio", "PSR against E[max SR] of N trials", "Bailey & López de Prado 2014", "existing", VA),
    ("CAGR", "equity^(ppy/n) - 1", "standard", "added", FX),
    ("Maximum drawdown", "min(equity / running peak - 1)", "standard", "existing", SL),
    ("Parametric VaR", "mu + z sigma", "J.P. Morgan RiskMetrics", "existing", LV + "level8_risk.py"),
    ("Historical VaR and CVaR", "empirical quantile and tail mean", "Rockafellar & Uryasev 2000", "existing", LV + "level8_risk.py"),
    ("Cornish-Fisher (modified) VaR", "quantile adjusted for skew and excess kurtosis", "Favre & Galeano 2002", "added", FX),
    ("CAPM alpha and beta", "r = a + b r_m", "Sharpe 1964", "existing", MX),
    ("Treynor ratio", "excess return / beta", "Treynor 1965", "existing", MX),
    ("Information ratio", "active return / tracking error", "Grinold & Kahn", "existing", MX),
    ("Tracking error", "sd(r - r_b) sqrt(ppy)", "standard", "existing", MX),
    ("Fama-French 3-factor regression", "r = a + b MKT + s SMB + h HML", "Fama & French 1993", "existing", LV + "level8_risk.py"),
    ("LEAN expectancy", "win rate x P/L ratio - loss rate", "QuantConnect LEAN", "existing", MX),
    ("Profit factor", "gross profit / gross loss", "standard", "existing", SL),
    ("Win rate, streaks, largest win / loss", "trade statistics", "QuantConnect LEAN", "existing", MX),
    ("MAE / MFE", "worst / best excursion inside each trade", "Sweeney 1997", "existing", SL),
    ("Sterling ratio", "CAGR / (avg yearly worst drawdown + 10 %)", "Deane Sterling Jones", "added", FX),
    ("Burke ratio", "CAGR / sqrt(sum of squared drawdowns)", "Burke 1994", "added", FX),
    ("Pain index and Pain ratio", "mean |drawdown|; CAGR / Pain index", "Zephyr Associates", "added", FX),
    ("Martin ratio", "CAGR / Ulcer index", "Martin 1987", "added", FX),
    ("Recovery factor", "net return / |max drawdown|", "QuantStats", "added", FX),
    ("Kappa-3 ratio", "(mean - MAR) / LPM3^(1/3)", "Kaplan & Knowles 2004", "added", FX),
    ("Rachev ratio", "expected tail gain / expected tail loss", "Biglova et al. 2004", "added", FX),
    ("Common sense ratio", "tail ratio x profit factor", "QuantStats", "added", FX),
    ("Payoff ratio", "average win / |average loss|", "standard", "added", FX),
    ("CPC index", "profit factor x win rate x payoff ratio", "QuantStats", "added", FX),
    ("Downside deviation", "sqrt(mean(min(r - MAR, 0)^2))", "Sortino & Price 1994", "added", FX),
    ("Hill tail index", "1 / mean(log of the k largest losses / k-th)", "Hill 1975", "added", FX),
    ("Up / down capture ratios", "strategy vs benchmark in up / down periods", "Morningstar", "added", FX),
    ("Modigliani M²", "Sharpe x benchmark volatility (+ rf)", "Modigliani & Modigliani 1997", "added", FX),
    ("Lo-adjusted Sharpe", "annualisation corrected for autocorrelation", "Lo 2002", "added", FX),
    ("Information coefficient (rank IC)", "Spearman(signal, forward return)", "Grinold & Kahn", "added", FX),
    ("Realised volatility", "sd of log returns x sqrt(ppy)", "standard", "existing", "cryptoscope/quant/volatility.py"),
    ("Parkinson volatility", "range-based: ln(H/L)^2 / (4 ln 2)", "Parkinson 1980", "existing", "cryptoscope/quant/volatility.py"),
    ("Garman-Klass volatility", "OHLC estimator", "Garman & Klass 1980", "existing", "cryptoscope/quant/volatility.py"),
    ("Yang-Zhang volatility", "overnight + open-close + Rogers-Satchell", "Yang & Zhang 2000", "existing", "cryptoscope/quant/volatility.py"),
    ("Rogers-Satchell volatility", "drift-independent OHLC variance", "Rogers & Satchell 1991", "added", FX),
    ("EWMA volatility", "s2_t = l s2_{t-1} + (1 - l) r2_{t-1}, l = 0.94", "RiskMetrics 1996", "added", FX),
    ("Shannon entropy of returns", "-sum p log2 p, normalised", "Shannon 1948", "added", FX),
    ("Average true range", "mean of max(H-L, |H-C_prev|, |L-C_prev|)", "Wilder 1978", "existing", SL),
    ("Bollinger bands / z-score", "SMA +/- k sd", "Bollinger", "existing", SL),
    ("Volatility drag", "mu_geo ~ mu_arith - s2/2", "standard", "existing", LV + "level4_opt.py"),
    ("Square-root market impact", "impact ~ Y sigma sqrt(Q / V)", "Almgren et al. 2005", "existing", LV + "level9_microstructure.py"),
    ("India VDA tax (s.115BBH / s.194S)", "31.2 % on each winning transfer, no set-off; 1 % TDS", "Income-tax Act", "existing", "cryptoscope/desk/india_tax.py"),
]

HFT: List[Entry] = [
    ("Market making with inventory control", "Avellaneda-Stoikov quotes, inventory skew", "Avellaneda & Stoikov 2008", "existing", "quotes computed in the microstructure lab; not traded (maker fee 0.10 % > 1-tick spread)"),
    ("Order book imbalance signals", "L1 / multi-level imbalance predicts the next mid move", "Cartea et al.; arXiv 2006.08682", "existing", "cryptoscope/quant/flow_risk.py + " + MS),
    ("Order flow imbalance (OFI)", "Cont-Kukanov-Stoikov", "Cont et al. 2014", "added", MS),
    ("Microprice", "size-weighted fair price", "Stoikov 2018", "existing", LV + "level9_microstructure.py"),
    ("Latency arbitrage", "react to price changes before others", "Budish, Cramton & Shim 2015; BIS WP 955", "no", "measured REST latency ~200 ms vs microseconds for co-located firms"),
    ("Cross-venue arbitrage", "same coin, different exchanges", "standard", "no", "fees + transfer delays + latency"),
    ("Triangular arbitrage", "currency loop mispricing", "standard", "no", "three taker fees exceed typical loops"),
    ("Statistical arbitrage (high-frequency)", "short-horizon mean reversion of related assets", "Avellaneda & Lee 2010", "no", "needs shorting and sub-second execution"),
    ("Queue position modelling", "probability a resting order fills from its queue rank", "Moallemi & Yuan 2016", "no", "needs L3 (order-by-order) data, not offered by Binance spot"),
    ("Rebate capture", "earn maker rebates on volume", "standard", "no", "rebates need VIP / market-maker programmes"),
    ("Tick-size / penny-jumping", "improve the best price by one tick", "standard", "no", "cannot be first in queue at 200 ms"),
    ("Iceberg / hidden order detection", "refills at one price beyond displayed size", "practice", "no", "needs continuous L2 + trade stream; research only"),
    ("Momentum ignition (detection)", "manipulative aggressive bursts", "SEC / SEBI enforcement", "no", "market abuse: only ever detected, never done"),
    ("Spoofing / layering (detection)", "orders placed to be cancelled", "Dodd-Frank s.747; SEBI PFUTP", "added", "cryptoscope/derivatives/walls.py: what became of large orders once the price reached them; detection only, doing it is illegal"),
    ("Quote stuffing (detection)", "message floods to slow others", "Egginton, Van Ness & Van Ness 2016", "no", "market abuse; not applicable"),
    ("Smart order routing", "split an order across venues by price and depth", "standard", "no", "single venue (Binance)"),
    ("Optimal execution (Almgren-Chriss)", "trade-off of impact cost and price risk", "Almgren & Chriss 2001", "added", MS),
    ("POV / TWAP / VWAP schedules", "participation and time slicing", "standard", "added", MS),
    ("Pre-trade risk checks", "size, price band, exposure checks before every order", "SEBI algo circular; MiFID II RTS 6", "existing", "cryptoscope/orchestrator/bots/risk_bot.py"),
    ("Kill switch", "immediate halt of all trading", "SEBI; MiFID II RTS 6 art. 12", "existing", "cryptoscope/execution/governor.py + Telegram /kill"),
    ("Order rate throttling", "cap messages per second", "exchange rules", "existing", "Binance weight-aware polling in the feeds"),
    ("Self-trade prevention", "do not cross your own orders", "exchange rules", "no", "one strategy, one side at a time (long only)"),
    ("Post-only / IOC / FOK order types", "maker-only, immediate-or-cancel, fill-or-kill", "exchange API", "no", "paper fills use market orders; testnet path supports limit orders"),
    ("Clock synchronisation (PTP / NTP)", "microsecond-accurate timestamps", "IEEE 1588", "added", "clock offset to Binance measured in " + MS),
    ("Latency measurement", "round-trip and percentile latency", "practice", "added", MS),
    ("Co-location", "servers in the exchange's data centre", "industry", "no", "not offered to retail on Binance; requirement listed"),
    ("Microwave / laser links", "fastest inter-venue transport", "industry", "no", "industry infrastructure"),
    ("Kernel bypass networking", "DPDK / Solarflare OpenOnload", "industry", "no", "requires dedicated servers and NICs"),
    ("FPGA order handling", "hardware tick-to-trade in nanoseconds", "industry", "no", "requires hardware"),
    ("Lock-free queues, CPU pinning, busy polling", "low-latency software design", "arXiv 2309.04259", "no", "Python on a laptop; not the bottleneck vs 200 ms network"),
    ("Binary protocols (SBE / FIX)", "compact order-entry encodings", "Binance SBE; FIX", "no", "REST / WebSocket JSON used"),
    ("WebSocket market data streams", "push instead of poll", "Binance API", "existing", "cryptoscope/market_data (live feeds)"),
    ("Direct L3 feeds (ITCH-style)", "order-by-order book", "Nasdaq ITCH", "no", "not available on Binance spot"),
    ("Tick-data backtesting with queue simulation", "event-driven fills from L3", "nautilus_trader", "no", "no L3 history; L2 walk used for paper fills"),
    ("Latency simulation in backtests", "delay orders by measured latency", "arXiv 2006.08682", "no", "bar-based Lab; fills at next open already assume a delay"),
    ("Adverse selection control (toxicity)", "VPIN / OFI gating", "Easley et al. 2012", "existing", "cryptoscope/quant/flow_risk.py (size shrink in RiskBot)"),
    ("Spread guard", "skip entries when the spread is wide", "LEAN SpreadExecutionModel", "existing", "cryptoscope/execution/fill_model.py"),
    ("Thin-book guard", "skip entries whose book walk costs too much", "nautilus_trader", "added", "cryptoscope/execution/fill_model.py"),
    ("Fee tier optimisation", "VIP levels, BNB fee discount", "Binance fee schedule", "existing", "Lab fee selector includes 7.5 bp (BNB); paper fills too"),
    ("Exchange minimum order size", "NOTIONAL filter (5 USDT)", "Binance filters", "added", "cryptoscope/orchestrator/bots/risk_bot.py"),
    ("Effective / realised spread monitoring", "cost of each trade vs mid", "SEC Rule 605", "added", MS),
    ("Price impact (Kyle lambda)", "impact per unit signed volume", "Kyle 1985", "added", MS),
    ("Trade-sign autocorrelation", "persistence of market order direction", "Lillo & Farmer 2004", "added", MS),
    ("Order arrival burstiness", "coefficient of variation of inter-arrival times", "Hawkes literature", "added", MS),
    ("Regulatory: SEBI algo framework (India)", "exchange-approved algos, unique algo ID, broker controls", "SEBI circular 2025", "no", "ZILLERS crypto never routes live orders; noted for the India terminal"),
    ("Regulatory: MiFID II RTS 6", "algo testing, kill switch, pre-trade controls, annual self-assessment", "EU 2017/589", "existing", "kill switch, pre-trade checks and audit trail exist; no live trading"),
    ("Regulatory: audit trail", "every decision recorded and reproducible", "SEC CAT; MiFID II", "existing", "cryptoscope/orchestrator/bots/journal_bot.py"),
    ("Backtest overfitting control", "DSR / PBO / CPCV before deployment", "Bailey et al.", "existing", VA),
    ("Stress / scenario testing", "replay extreme periods", "MiFID II RTS 6", "existing", "cryptoscope/backtesting/risk_exercises.py"),
    ("Feasibility check (cost vs move vs latency)", "can sub-second trading pay its costs here?", "ZILLERS", "added", MS),
]

ANALYTICS: List[Entry] = [
    ("Roll spread estimator", "2 sqrt(-cov(dp_t, dp_{t-1}))", "Roll 1984", "added", MS),
    ("Corwin-Schultz high-low spread", "two-bar range estimator", "Corwin & Schultz 2012", "added", MS),
    ("Abdi-Ranaldo spread", "close vs mid-range estimator", "Abdi & Ranaldo 2017", "added", MS),
    ("Amihud illiquidity", "mean |r| / dollar volume", "Amihud 2002", "added", MS),
    ("Kyle's lambda", "OLS of dmid on signed volume", "Kyle 1985", "added", MS),
    ("Order flow imbalance", "Cont-Kukanov-Stoikov e_n", "Cont et al. 2014", "added", MS),
    ("Effective spread", "2 d (p - mid) / mid", "SEC Rule 605", "added", MS),
    ("Realised spread (5 s)", "2 d (p - mid_{t+5s}) / mid", "SEC Rule 605", "added", MS),
    ("Price impact (5 s)", "2 d (mid_{t+5s} - mid) / mid", "Hasbrouck 2007", "added", MS),
    ("Trade-sign autocorrelation", "corr(sign_t, sign_{t-1})", "Lillo & Farmer 2004", "added", MS),
    ("Arrival burstiness", "sd / mean of inter-arrival times", "Hawkes literature", "added", MS),
    ("Microprice", "(b Qa + a Qb) / (Qa + Qb)", "Stoikov 2018", "existing", LV + "level9_microstructure.py"),
    ("L1 and multi-level book imbalance", "(Qb - Qa) / (Qb + Qa)", "Cartea et al.", "existing", LV + "level9_microstructure.py"),
    ("Depth within +/- 10 bp", "USD resting near the mid", "practice", "added", MS),
    ("VPIN", "volume-bucket order imbalance", "Easley et al. 2012", "existing", "cryptoscope/quant/flow_risk.py"),
    ("Cumulative volume delta and divergence", "running buy - sell volume", "practice", "existing", "cryptoscope/quant/order_flow.py"),
    ("Market structure readings", "funding, open interest, book, trades", "ZILLERS", "existing", "cryptoscope/desk/market_structure.py"),
    ("Volatility regime classification", "realised vol vs history", "ZILLERS", "existing", "cryptoscope/quant/volatility.py"),
    ("BTC trend gate / funding filter", "veto-only market filters", "ZILLERS", "existing", "cryptoscope/quant/market_filters.py"),
    ("Correlation matrix of positions", "pairwise correlation cap", "standard", "existing", "cryptoscope/orchestrator/bots/risk_bot.py"),
    ("Beta / alpha vs BTC", "CAPM on strategy returns", "Sharpe 1964", "existing", MX),
    ("Rolling Sharpe", "windowed Sharpe", "standard", "existing", MX),
    ("Monthly returns heatmap", "compounded per month", "QuantConnect LEAN", "existing", MX),
    ("Worst drawdown periods", "start / trough / recovery", "QuantConnect LEAN", "existing", MX),
    ("Signal-source accuracy (insight scores)", "calls right within 4 h vs base rate", "QuantConnect LEAN", "existing", "cryptoscope/desk/insight_scores.py"),
    ("Meta-label shadow report", "would the filter have helped?", "López de Prado 2018", "existing", "cryptoscope/desk/pnl.py"),
    ("Learning agent lessons", "losing contexts with FDR control and retirement", "ZILLERS", "added", "cryptoscope/learning"),
    ("Gate audit", "outcomes of what each veto blocked", "ZILLERS", "added", "cryptoscope/learning/lessons.py"),
    ("Counterfactual scoring of vetoed trades", "replay with stop / target / time limit", "ZILLERS", "added", "cryptoscope/learning/outcomes.py"),
    ("Bias check (lookahead / startup)", "truncation and late-start tests", "freqtrade", "added", "cryptoscope/desk/bias_check.py"),
    ("Parameter robustness map", "Sharpe surface, plateau, DSR of best cell", "backtesting.py; vectorbt", "added", "cryptoscope/desk/param_map.py"),
    ("LEAN cross-check", "independent engine, trade by trade", "QuantConnect LEAN", "added", "cryptoscope/desk/lean_crosscheck.py"),
    ("Permutation p-value", "timing vs random exposure", "White 2000", "existing", "cryptoscope/desk/engine.py"),
    ("Promotion gate (OOS trades, DSR, PBO, expectancy)", "deploy only what survives", "Bailey & López de Prado", "existing", SL),
    ("Indicator catalog (pandas-ta-classic)", "~270 indicator functions computed and audited for lookahead", "pandas-ta-classic", "existing", "cryptoscope/desk/indicator_catalog.py"),
    ("India crypto tax view", "per FY, no set-off, TDS", "Income-tax Act", "added", "cryptoscope/desk/india_tax.py"),
    ("Scanner potential ranking", "multi-factor coin ranking", "ZILLERS", "existing", "cryptoscope/desk/scanner.py"),
    ("Funnel analysis", "signals -> intents -> debate -> risk -> fills", "ZILLERS", "existing", "cryptoscope/desk/pnl.py"),
    ("P&L by tier, coin, exit reason", "attribution tables", "ZILLERS", "existing", "cryptoscope/desk/pnl.py"),
    ("Hurst / variance ratio regime tests", "trending vs mean-reverting", "Hurst; Lo & MacKinlay", "added", FX),
    ("Tail-risk profile (Hill, Cornish-Fisher, Rachev)", "fat-tail diagnostics", "Hill; Favre & Galeano", "added", FX),
    ("Autocorrelation-adjusted Sharpe", "Lo 2002", "Lo 2002", "added", FX),
    ("Rogers-Satchell / EWMA volatility", "OHLC and decayed estimators", "RS 1991; RiskMetrics", "added", FX),
    ("Up / down capture vs BTC", "regime behaviour vs benchmark", "Morningstar", "added", FX),
    ("Alpha158 cross-sectional features", "rolling z-scores, ROC", "Qlib", "existing", "core/quant/factors/alpha158.py"),
    ("PCA of coin returns", "common factors", "standard", "existing", LV + "level3_linalg.py"),
    ("Stationarity tests on spreads", "ADF + half-life", "standard", "existing", "cryptoscope/quant/stat_arb.py"),
    ("Execution cost estimate (Almgren-Chriss)", "expected cost and risk of a sale", "Almgren & Chriss 2001", "added", MS),
    ("Latency and clock offset monitor", "REST round trip, server time offset", "practice", "added", MS),
    ("Fill realism stats (spread / thin-book skips)", "entries skipped for cost reasons", "LEAN; nautilus_trader", "added", "cryptoscope/orchestrator/bots/execution_bot.py"),
    ("Paper account vs exchange minimum", "orders below 5 USDT refused", "Binance filters", "added", "cryptoscope/orchestrator/bots/risk_bot.py"),
]

# Second open-source review (freqtrade FreqAI, Qlib, Jesse, Hummingbot, TradingAgents, TradingView bots), 2026-11-23.
ALGORITHMS += [
    ("Anchored walk-forward parameter optimiser", "best in-sample cell per fold, tested on the next window; DSR of the OOS series",
     "Pardo 2008; freqtrade hyperopt", "added", "cryptoscope/desk/walk_forward.py"),
    ("Dissimilarity index (outlier gate)", "DI = mean kNN distance of a new row / mean train distance; skip if DI > 1",
     "freqtrade FreqAI", "added", "core/quant/meta_ml.py"),
    ("Rolling-window model retraining", "train only on the most recent N labelled trades", "freqtrade FreqAI", "added", "core/quant/meta_ml.py"),
    ("Cross-sectional ML ranking (LightGBM)", "predict next-period return rank from 12 features; trained on finished rebalances only",
     "Microsoft Qlib", "added", "cryptoscope/desk/ml_ranker.py"),
]
HFT += [
    ("Maker (post-only) entries", "rest a limit at the bid; filled only once the market trades below it, else cancelled",
     "Hummingbot; Binance maker fees", "added", "cryptoscope/execution/fill_model.py + execution_bot.py"),
    ("BNB fee discount in fills", "0.075 % instead of 0.1 % per side", "Binance fee schedule", "added", "cryptoscope/execution/paper_capital.py"),
]
ANALYTICS += [
    ("Intrabar first-touch check", "1-minute bars decide whether stop or target was hit first inside a bar", "Jesse", "added",
     "cryptoscope/desk/intrabar.py"),
    ("News analyst (veto-only)", "24 h RSS headlines per coin, finance lexicon, serious-event words", "TradingAgents", "added",
     "cryptoscope/agents/analyst_team.py"),
    ("Fundamental analyst (veto-only)", "market cap floor, FDV / market cap dilution ratio (CoinPaprika / CoinLore)", "TradingAgents", "added",
     "cryptoscope/agents/analyst_team.py"),
    ("Per-strategy controllers", "switch, budget, max positions and coins per strategy, applied live", "Hummingbot V2", "added",
     "cryptoscope/execution/controllers.py"),
]
HFT += [
    ("Portfolio heat cap", "sum over open positions of size x stop distance <= 2 % of NAV", "Van Tharp; practice", "added",
     "cryptoscope/orchestrator/bots/risk_bot.py (OPEN_RISK_CAP)"),
    ("Short-term scalping on 1m / 5m bars", "small target, quick exit; only after the Lab gate", "practice", "added",
     "desk/strategy_lab.py SCALPERS + lab_signal_bot.py (measured: all lose 0.15-0.39 % per trade after fees today)"),
]
ALGORITHMS += [
    ("Edge-proportional position sizing", "size x(1 + 0.25 (t - 1)) while live t-stat >= 2, max 33 % NAV; x0.5 while losing",
     "fractional Kelly practice", "added", "cryptoscope/learning/adapt.py"),
    ("Strategy decay detection", "switch off when mean + 1.96 se < 0 over >= 20 live trades", "practice", "added",
     "cryptoscope/learning/adapt.py"),
    ("Regime-conditioned risk budget", "jump model on BTC 4h; bear regime halves strategy budgets", "Shu, Yu & Mulvey 2024", "added",
     "cryptoscope/learning/adapt.py + execution/controllers.py"),
    ("Paired replay test for exit rules", "scale-out vs plain bracket on the same decisions, paired t", "ZILLERS", "added",
     "cryptoscope/learning/outcomes.py + adapt.py"),
]
ANALYTICS += [
    ("Monte Carlo risk of ruin", "bootstrap 100 future trades from your own, 2,000 paths", "Vince; practice", "added", "cryptoscope/desk/pnl.py"),
    ("P&L by entry hour and weekday", "seasonality of your own trades", "practice", "added", "cryptoscope/desk/pnl.py"),
    ("Derivatives positioning analyst", "24 h open-interest jump with price, long/short account ratio", "Binance futures data", "added",
     "cryptoscope/agents/analyst_team.py"),
]
ALGORITHMS += [
    ("Regime-gated strategy selection", "trend_up / range / mixed from efficiency ratio + EMA50 slope; variants trade only in their regime; daily re-gating",
     "regime-switching literature; Kaufman ER", "added", "desk/strategy_lab.py REGIME_STRATEGIES + learning/adapt.py"),
    ("Fleet-trained decision model", "LightGBM on the fleet's own replayed decisions, purged walk-forward, enforce only with t >= 2",
     "López de Prado meta-labeling", "added", "cryptoscope/learning/decision_model.py"),
]
ANALYTICS += [
    ("Meme-coin liquidity ranking", "24 h USDT volume of meme coins, top N traded at half size", "practice", "added", "cryptoscope/desk/meme_coins.py"),
]
# Third open-source review (docs/OPEN_SOURCE_FEATURES_3.md: smart-money-concepts, flowsurface, ccxt, JaneStreetETC22,
# tradingview-indicator-for-ai-agents, RD-Agent, Kronos, day-trader-skill, textual), 2026-12-06.
ALGORITHMS += [
    ("LLM factor-mining loop (grammar-only)", "LLM proposes factor expressions in a whitelisted grammar; each is judged by "
     "cross-sectional rank IC on a 70/30 split with a Bonferroni bar over every trial ever tried", "Microsoft RD-Agent", "added",
     "cryptoscope/research/factor_agent.py"),
    ("Kronos K-line foundation model forecast", "tokenised OHLCV, 8 sampled paths -> quantile bands; scored by pinball loss vs naive",
     "shiyu-coder/Kronos (MIT, pinned commit)", "added", "cryptoscope/engines/workers/chronos_forecast.py (engine 'kronos')"),
]
HFT += [
    ("Order-flow footprint", "aggTrades binned by price row per bar: bid x ask volume, 3:1 diagonal imbalance, stacked "
     "imbalances, bar POC / value area, delta, CVD, absorption", "flowsurface", "added", "cryptoscope/desk/footprint.py"),
    ("Cross-exchange arbitrage scanner", "best bid on venue A minus best ask on venue B, net of both taker fees; logged",
     "ccxt; Jane Street ETC bot (JaneStreetETC22)", "added", "cryptoscope/desk/arb_scanner.py (measured: no net edge for retail)"),
    ("Triangular arbitrage scanner", "USDT -> X -> Y -> USDT at top-of-book, 3 taker fees", "JaneStreetETC22", "added",
     "cryptoscope/desk/arb_scanner.py"),
]
# Fifth open-source review (docs/OPEN_SOURCE_FEATURES_5.md: a 20-repo AI-trading-stack list), 2026-12-11.
ANALYTICS += [
    ("finBERT news sentiment", "ProsusAI/finbert classifies each crypto-news headline; score = P(pos) - P(neg); per-coin "
     "24 h mean logged with every debate as context (no veto)", "ProsusAI/finBERT (Apache-2.0)", "added",
     "cryptoscope/agents/news_sentiment.py, engines/workers/finbert_sentiment.py"),
    ("Candlestick pattern edge test", "17 TA-Lib-style patterns sized against the last 10 bars; next-open entry, h-bar "
     "hold, net of fees vs the every-bar base rate; Bonferroni over 16 directional patterns", "TA-Lib CDL* functions",
     "added", "cryptoscope/desk/candle_patterns.py"),
    ("Read-only MCP server", "agents read P&L, daily log, day plan, chart digest, patterns, news sentiment, lessons and Lab "
     "forecasts over MCP stdio; no order tools", "alpaca-mcp-server; HKUDS/AI-Trader", "added", "cryptoscope/mcp/server.py"),
]
ANALYTICS += [
    ("Liquidity pools and sweeps", "equal swing highs/lows within 0.15 %; a wick through and close back = sweep",
     "joshyattridge/smart-money-concepts", "added", "cryptoscope/desk/smc.py"),
    ("Previous-day levels and sessions", "PDH / PDL / PDC from closed UTC days; Asia / London / New York sessions",
     "joshyattridge/smart-money-concepts", "added", "cryptoscope/desk/smc.py"),
    ("Chart digest for the AI debate", "closed-bar facts (trend, momentum, volatility, SMC, liquidity, levels) as text in the "
     "debate prompt; context only, never a vote", "roan-maverick/tradingview-indicator-for-ai-agents", "added",
     "cryptoscope/agents/chart_digest.py + orchestrator/bots/debate_bot.py"),
    ("Daily trading plan", "per coin: PDH/PDL, 7-day range, opening range, VWAP, ATR; LONG BIAS / NEUTRAL / CAUTION / "
     "STAND ASIDE from regime and protections", "Jakeschincariol/day-trader-skill", "added", "cryptoscope/desk/day_plan.py"),
    ("Terminal UI", "read-only Textual dashboard over the HTTP API", "Textualize/textual", "added", "cryptoscope/tui/"),
]
# Fourth pass: Bloomberg-terminal replacement list (fck-bloomberg-tradingview.fullist.dev) and Jane Street kits
# (fck-janestreet.fullist.dev), 2026-12-06. Independent implementations; research / display / veto-shrink only.
ALGORITHMS += [
    ("Fund-size profile", "tier by NAV (micro..institutional) -> positions, order share, risk per trade, participation; "
     "square-root impact; vetoes FUND_MAX_POSITIONS / FUND_LIQUIDITY / FUND_COST, shrinks otherwise",
     "square-root market-impact law; Bloomberg PORT idea", "added", "cryptoscope/execution/fund_profile.py (RiskBot)"),
    ("Reversible strategy decay switch", "decay off -> retry after 48 h doubling to 14 days; paper probation at 0.25x; "
     "operator pin keeps a paper strategy on at minimum size; admin-off never touched",
     "fix for 6 Dec CONTROLLER_OFF blocking", "added", "cryptoscope/learning/adapt.py edge_and_decay"),
]
HFT += [
    ("Markouts (adverse selection)", "price 1 / 5 / 15 / 60 min after every entry fill, mean, t-stat, per coin, verdict",
     "Jane Street: adverse selection", "added", "cryptoscope/desk/markouts.py (P&L MRK)"),
    ("Lead-lag cross-correlation", "corr(BTC return k bars earlier, coin return) for k = -5..5, 5 % and Bonferroni bars",
     "Jane Street: information propagation", "added", "cryptoscope/desk/lead_lag.py (Markets LL)"),
]
ANALYTICS += [
    ("Portfolio risk (PORT)", "historical-simulation VaR / CVaR 95 % 1 day, risk contributions w(Sw)/w'Sw, "
     "diversification ratio, correlation, loss if every stop hits", "Bloomberg PORT; Riskfolio-Lib", "added",
     "cryptoscope/desk/port_risk.py (P&L)"),
    ("US Treasury yield curve (YCRV)", "par curve today vs a month ago, 2s10s / 3m10y spreads, inversion flag",
     "Bloomberg YCRV; home.treasury.gov", "added", "cryptoscope/desk/macro_rates.py (Markets)"),
    ("Dollar exchange rates (FXIP)", "USD vs EUR / JPY / GBP / CNY / CHF / INR, 1-month change, broad dollar move",
     "Bloomberg FXIP; Frankfurter (ECB)", "added", "cryptoscope/desk/macro_rates.py (Markets)"),
    ("Relative rotation graph", "RS-Ratio / RS-Momentum vs BTC with tails; leading / weakening / lagging / improving",
     "StockCharts RRG idea", "added", "cryptoscope/desk/rrg.py (Markets)"),
    ("Command bar", "coin + function mnemonic (GP, DES, FP, PORT, YCRV, RRG ...) opens the page; navigation only",
     "Bloomberg Terminal", "added", "cryptoscope/dashboard/static/cmdbar.js"),
    ("Push alerts (ALRT via ntfy)", "alerts also pushed to an ntfy topic (https only, HTML stripped)", "ntfy",
     "added", "cryptoscope/telegram/notify.py"),
]

_EXTRA_STRATEGIES_ADDED = [
    ("TradingView alert signals", "webhook alert -> trade idea that still goes through debate, analysts, controller and risk",
     "TradingView webhook bots", "added", "cryptoscope/desk/tradingview.py"),
    ("ML-ranked rotation", "rotation picking the top coins by the Qlib-style ranker instead of momentum", "Microsoft Qlib", "added",
     "cryptoscope/desk/rotation.py (selection 'ml')"),
]


def _strategies() -> List[Entry]:
    try:
        from cryptoscope.desk.strategy_lab import STRATEGIES as LAB
        added = set(list(LAB)[38:])
        lab = [(label, f"Lab candidate '{key}' ({family}); rules in the module docstring", "see " + SL,
                "added" if key in added else "existing", SL) for key, (label, family, _fn) in LAB.items()]
    except Exception:
        lab = []
    return lab + _EXTRA_STRATEGIES + _EXTRA_STRATEGIES_ADDED


def catalog() -> Dict[str, List[Dict[str, str]]]:
    cats = {"Algorithms": ALGORITHMS, "Strategies": _strategies(), "Formulas": FORMULAS,
            "HFT techniques & requirements": HFT, "Quant analytics": ANALYTICS}
    return {k: [dict(zip(("name", "formula", "source", "status", "where"), e)) for e in v] for k, v in cats.items()}


def summary() -> Dict[str, Dict[str, int]]:
    return {k: dict(Counter(e["status"] for e in v), total=len(v)) for k, v in catalog().items()}


def markdown() -> str:
    lines = ["# Quant catalog", "",
             "Algorithms, strategies, formulas, HFT techniques & requirements and quant analytics from the literature "
             "and open-source tools, mapped to ZILLERS crypto. Generated by `python -m cryptoscope.research.catalog`.", "",
             "Status: **existing** = already in ZILLERS · **added** = implemented in this review (2026-11-23) · "
             "**no** = not implemented here, with the reason.", "",
             "Adding a strategy never deploys it: every Lab candidate must pass the bias check and the promotion gate "
             "(at least 100 out-of-sample trades, Deflated-Sharpe p < 0.05, PBO < 0.3, positive expectancy after fees).", ""]
    lines += ["| Category | Total | Existing | Added | Not here |", "|---|---|---|---|---|"]
    for k, s in summary().items():
        lines.append(f"| {k} | {s['total']} | {s.get('existing', 0)} | {s.get('added', 0)} | {s.get('no', 0)} |")
    for k, rows in catalog().items():
        lines += ["", f"## {k} ({len(rows)})", "", "| # | Name | Formula / idea | Source | Status | Where / why not |", "|---|---|---|---|---|---|"]
        for i, e in enumerate(rows, 1):
            cell = lambda v: str(v).replace("|", "/")  # noqa: E731
            lines.append(f"| {i} | {cell(e['name'])} | {cell(e['formula'])} | {cell(e['source'])} | {e['status']} | {cell(e['where'])} |")
    lines += ["", "## Sources", "", __doc__.split("Main sources:", 1)[1].strip(), ""]
    return "\n".join(lines)


if __name__ == "__main__":
    out = ROOT / "docs" / "QUANT_CATALOG.md"
    out.write_text(markdown(), encoding="utf-8")
    print(f"wrote {out}")
    for k, s in summary().items():
        print(f"  {k}: {s}")
