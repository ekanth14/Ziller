"""QuantBot: Statistical volatility regimes, CVD order-flow absorption, and cointegration edge."""

import logging
import os
from typing import Any, Dict, List, Optional

from cryptoscope.orchestrator.base_bot import BaseBot
from cryptoscope.orchestrator.event_bus import EventBus
from cryptoscope.orchestrator.events import BaseEvent, MarketUpdate, Signal
from cryptoscope.quant.volatility import volatility_regime_analysis
from cryptoscope.quant.order_flow import analyze_order_flow

logger = logging.getLogger("cryptoscope.orchestrator.quant_bot")

# volatility_regime_analysis names its compressed regime COMPRESSION_SQUEEZE (the older names are kept for safety)
COMPRESSED = {"COMPRESSION_SQUEEZE", "EXTREME_COMPRESSION", "COMPRESSION"}


class QuantBot(BaseBot):
    """Quantitative risk, volatility regime, and order-flow alpha bot.

    Calculates institutional volatility estimators (Parkinson, Garman-Klass, Yang-Zhang),
    compression ratios, and Cumulative Volume Delta (CVD) divergences.

    Until 2026-12-06 it read keys the analysers never return (`bullish_absorption`, regime `COMPRESSION`), so it
    never emitted a signal. Repaired, its BUY signals were replayed on 29.7k stored 15m bars of 33 coins with the
    fleet's SCALP bracket (0.8 % / 0.8 %, 16 bars, 20 bp fees): -29.0 bp per trade, 42 % wins, versus -26.5 bp and
    43 % for an entry on every bar. No edge, so its signals are SHADOW by default: journaled (they show on the
    LIVE page as the quant_alpha source) but not traded. ZILLERS_QUANT_TRADES=1 lets them trade.
    """

    def __init__(self, bus: EventBus, name: str = "quant_bot", trade: Optional[bool] = None):
        super().__init__(name, bus)
        self.subscribe(MarketUpdate)
        self.latest_regimes: Dict[str, Dict[str, Any]] = {}
        self.trade = (os.environ.get("ZILLERS_QUANT_TRADES", "0") == "1") if trade is None else bool(trade)
        self.signals_emitted = 0

    async def on_event(self, event: BaseEvent) -> None:
        if isinstance(event, MarketUpdate):
            await self._compute_quant_metrics(event)

    async def _compute_quant_metrics(self, update: MarketUpdate) -> None:
        candles = update.candles
        if len(candles) < 20:
            return

        try:
            vol_metrics = volatility_regime_analysis(candles)
            flow_metrics = analyze_order_flow(candles)

            regime = vol_metrics.get("regime", "NORMAL_FLOW")
            compression = vol_metrics.get("compression_ratio", 1.0)
            breakout_ready = vol_metrics.get("breakout_readiness_pct", 0.0)

            # detect_cvd_divergence returns {"divergence": "BULLISH_ABSORPTION" | "BEARISH_ABSORPTION" | ...}
            div_kind = str((flow_metrics.get("divergence") or {}).get("divergence") or "NONE")
            has_absorption_buy = div_kind == "BULLISH_ABSORPTION"
            has_absorption_sell = div_kind == "BEARISH_ABSORPTION"

            direction = "HOLD"
            confidence = 0.50
            reasons = []

            if regime in COMPRESSED and breakout_ready > 60:
                reasons.append(f"Volatility compression ({compression:.2f}) with high breakout readiness ({breakout_ready}%)")
                if has_absorption_buy:
                    direction = "BUY"
                    confidence = 0.80
                    reasons.append("Bullish institutional absorption divergence detected on CVD")
                elif has_absorption_sell:
                    direction = "SELL"
                    confidence = 0.80
                    reasons.append("Bearish exhaustion divergence detected on CVD")
            elif has_absorption_buy:
                direction = "BUY"
                confidence = 0.70
                reasons.append("Bullish volume delta divergence")
            elif has_absorption_sell:
                direction = "SELL"
                confidence = 0.70
                reasons.append("Bearish volume delta divergence")

            sig = Signal(
                strategy_id="quant_alpha",
                symbol=update.symbol,
                timeframe="15m",
                direction=direction,
                confidence=confidence,
                indicators={
                    "regime": regime,
                    "compression_ratio": round(compression, 3),
                    "breakout_readiness_pct": breakout_ready,
                    "buy_volume_ratio": flow_metrics.get("buy_volume_ratio", 0.5),
                    "taker_dominance": flow_metrics.get("taker_dominance", "BALANCED"),
                    "divergence": div_kind,
                    "shadow": not self.trade,      # StrategyBot journals nothing more for a shadow signal
                },
                reasons=reasons
            )
            self.latest_regimes[update.symbol] = {
                "regime": regime,
                "compression": compression,
                "direction": direction
            }
            if direction != "HOLD":
                self.signals_emitted += 1
                await self.emit(sig)

        except Exception as exc:
            logger.error("[%s] Quant metrics failed for %s: %s", self.name, update.symbol, exc)

    def get_health_details(self) -> Dict[str, Any]:
        return {"latest_regimes": self.latest_regimes, "trading": self.trade, "signals_emitted": self.signals_emitted,
                "compressed": sum(1 for r in self.latest_regimes.values() if r.get("regime") in COMPRESSED)}
