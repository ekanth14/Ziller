"""Which fleet owns a persisted position.

PAPER and TESTNET fleets share work/runtime/orchestrator_execution.db. A fleet takes over only its own rows:
PAPER never touches exchange positions, TESTNET leaves PAPER's simulated ones alone but still loads unknown/LIVE
rows (and halts on them). Used by the execution bot (what to load) and the dashboard (what blocks a mode switch or
an autopilot rotation), so both agree.
"""
from __future__ import annotations

from typing import Any


def fleet_owns(fleet_mode: Any, row_mode: Any) -> bool:
    fleet_mode = str(fleet_mode or "").upper()
    row_mode = str(row_mode or "UNKNOWN").upper()
    if fleet_mode == "PAPER":
        return row_mode in ("PAPER", "UNKNOWN")
    if fleet_mode == "TESTNET":
        return row_mode != "PAPER"
    return True
