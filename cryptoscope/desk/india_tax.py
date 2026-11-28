"""India crypto (VDA) tax view of the paper fleet's closed trades (idea from trader-skill's `trader-tax` lot
tracker, adapted to Indian rules; independent implementation).

Rules applied (Income-tax Act 1961 s.115BBH / s.194S; the Income-tax Act 2025 keeps the same VDA treatment):
- Every transfer of a virtual digital asset is taxed on its own: gain = sale consideration - cost of
  acquisition. No other expense is deductible (exchange fees are not), so the gain is computed before fees.
- Gains are taxed at a flat 30 % plus 4 % health & education cess = 31.2 % (surcharge not modelled).
- A loss on one transfer cannot be set off against a gain on another, nor carried forward: only winning
  transfers are taxed, losing ones are simply lost.
- 1 % TDS (s.194S) is withheld on the sale consideration by Indian exchanges. It is a credit against the
  final tax, so it matters as a cash-flow drag (and a refund when the tax is lower). Offshore exchanges
  such as Binance do not withhold it; it is shown "if traded on an Indian exchange".
Financial year: 1 April - 31 March, Indian time. Paper trades only; an estimate, not tax advice.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

TAX_RATE = 0.30
CESS = 0.04
EFFECTIVE = TAX_RATE * (1 + CESS)     # 0.312
TDS_RATE = 0.01
IST = timezone(timedelta(hours=5, minutes=30))


def financial_year(ts: float) -> str:
    d = datetime.fromtimestamp(ts, IST)
    start = d.year if d.month >= 4 else d.year - 1
    return f"FY {start}-{str(start + 1)[-2:]}"


def transfer(t: Dict[str, Any]) -> Dict[str, float]:
    """One closed long trade as a VDA transfer: gross gain (fees not deductible), tax and TDS."""
    qty, entry, exit_ = float(t["quantity"]), float(t["entry_price"]), float(t["exit_price"])
    consideration = exit_ * qty
    gain = consideration - entry * qty
    return {"consideration": consideration, "gain": gain, "tax": max(0.0, gain) * EFFECTIVE,
            "tds": consideration * TDS_RATE, "net_pnl": float(t.get("pnl_usd") or 0.0)}


def summary(closed: Sequence[Dict[str, Any]], usd_inr: Optional[float] = None) -> Dict[str, Any]:
    years: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for t in closed:
        if str(t.get("side", "BUY")).upper() not in ("BUY", "LONG"):
            continue                                   # the fleet is long-only spot
        x = transfer(t)
        y = years[financial_year(float(t["timestamp"]))]
        y["transfers"] += 1
        y["winning"] += x["gain"] > 0
        y["consideration"] += x["consideration"]
        y["gains"] += max(0.0, x["gain"])
        y["losses_disallowed"] += min(0.0, x["gain"])
        y["gross_pnl"] += x["gain"]
        y["net_pnl"] += x["net_pnl"]
        y["tax"] += x["tax"]
        y["tds"] += x["tds"]
    rows = []
    for fy in sorted(years):
        y = years[fy]
        after = y["net_pnl"] - y["tax"]
        rows.append({"fy": fy, **{k: (int(v) if k in ("transfers", "winning") else round(v, 4)) for k, v in y.items()},
                     "after_tax_pnl": round(after, 4),
                     # tax as a share of the net result: above 100 % (or with a net loss) shows the no-set-off penalty
                     "tax_on_net": (y["tax"] / y["net_pnl"]) if y["net_pnl"] > 0 else None,
                     "tds_refund_due": round(max(0.0, y["tds"] - y["tax"]), 4)})
    total = {k: round(sum(r[k] for r in rows), 4) for k in ("transfers", "gains", "losses_disallowed", "net_pnl",
                                                             "tax", "tds", "after_tax_pnl")} if rows else {}
    return {"status": "OK", "currency": "USDT", "usd_inr": usd_inr, "rate": EFFECTIVE, "tds_rate": TDS_RATE,
            "years": rows, "total": total, "rules": __doc__.split("Rules applied", 1)[1].strip()}
