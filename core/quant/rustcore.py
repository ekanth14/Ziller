"""Optional Rust core (rust/), loaded through ctypes. Sibling of native.py, which loads the C++ kernels.

The Python implementations stay the source of truth. Every function here returns None when the library is
missing, blocked, switched off (ZILLERS_NO_RUST=1) or cannot handle the input, and the caller then runs the
Python code. Results are identical bit for bit (tests/test_rust_core.py).

Build the library with:  python rust/build.py
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import numpy as np

_ABI = 2
_U64 = ctypes.c_uint64
_MASK = 2 ** 64 - 1


def _path() -> Path:
    name = ("zillers_core.dll" if sys.platform.startswith("win")
            else "libzillers_core.dylib" if sys.platform == "darwin" else "libzillers_core.so")
    env = os.environ.get("ZILLERS_RUST_LIB")
    return Path(env) if env else Path(__file__).resolve().parent / "_native" / name


def _ptr(a: np.ndarray, ctype):
    return a.ctypes.data_as(ctypes.POINTER(ctype))


def _seed_words(seed: int) -> Optional[tuple]:
    """The state numpy derives from `seed`, as four 64-bit words."""
    st = np.random.default_rng(seed).bit_generator.state
    if st.get("bit_generator") != "PCG64" or st.get("has_uint32"):
        return None
    s, inc = st["state"]["state"], st["state"]["inc"]
    return s >> 64, s & _MASK, inc >> 64, inc & _MASK


def _load():
    if os.environ.get("ZILLERS_NO_RUST", "").lower() in {"1", "true", "yes"}:
        return None
    try:
        lib = ctypes.CDLL(str(_path()))
        lib.zr_abi_version.restype = ctypes.c_int64
        if lib.zr_abi_version() != _ABI:
            return None
        dp, size = ctypes.POINTER(ctypes.c_double), ctypes.c_size_t
        for fn in (lib.zr_shuffle, lib.zr_significance, lib.zr_jump_states, lib.zr_regime_labels):
            fn.restype = ctypes.c_int64
        lib.zr_shuffle.argtypes = [dp, size, _U64, _U64, _U64, _U64]
        lib.zr_significance.argtypes = [dp, dp, size, size, size, ctypes.c_double, ctypes.c_double, _U64, _U64, _U64, _U64,
                                        ctypes.POINTER(_U64)]
        lib.zr_jump_states.argtypes = [dp, size, ctypes.c_double, size, size, size, size, ctypes.POINTER(ctypes.c_uint8),
                                       ctypes.POINTER(ctypes.c_int64), size, ctypes.POINTER(ctypes.c_int8)]
        lib.zr_regime_labels.argtypes = [dp, size, size, ctypes.POINTER(ctypes.c_uint8)]
        # numpy may change its random stream in a new version; then the Rust copy must not be used
        mine, words = np.arange(257, dtype=float), _seed_words(7)
        if words is None or lib.zr_shuffle(_ptr(mine, ctypes.c_double), len(mine), *words) != 0:
            return None
        return lib if np.array_equal(mine, np.random.default_rng(7).permutation(np.arange(257, dtype=float))) else None
    except (OSError, AttributeError, KeyError):
        return None


_LIB = _load()
AVAILABLE = _LIB is not None


def permutation_hits(votes: np.ndarray, fwd: np.ndarray, max_draws: int, stop_hits: int, seed: int, active: int,
                     actual: float) -> Optional[Tuple[int, int]]:
    """engine.permutation_hits: (hits, draws used); None if unavailable."""
    if _LIB is None or len(votes) != len(fwd) or max_draws < 1 or stop_hits < 1:
        return None
    words = _seed_words(seed)
    if words is None:
        return None
    v, r = np.ascontiguousarray(votes, dtype=float), np.ascontiguousarray(fwd, dtype=float)
    used = _U64(0)
    hits = _LIB.zr_significance(_ptr(v, ctypes.c_double), _ptr(r, ctypes.c_double), len(v), max_draws, stop_hits, float(active),
                                actual, *words, ctypes.byref(used))
    return None if hits < 0 else (int(hits), int(used.value))


def jump_states(close: Sequence[float], lam: float, warmup: int, decode_window: int, w: int, fit_window: Optional[int],
                due: np.ndarray) -> Optional[List[Optional[int]]]:
    """jump_model.online_bull_states for closes that are all positive and finite; None if unavailable."""
    n = len(close)
    fits = np.flatnonzero(due)
    fits = fits[fits >= warmup]
    if _LIB is None or warmup < 2 or len(fits) == 0:
        return None
    with np.errstate(all="ignore"):
        lc = np.log(np.asarray(close, dtype=float))
    if not np.isfinite(lc).all():
        return None
    starts, seen = [], {}
    for t in fits:              # the rows numpy picks as starting centroids depend only on the number of rows
        rows = int(min(t, fit_window)) if fit_window else int(t)
        if rows not in seen:
            seen[rows] = np.random.default_rng(0).choice(rows, 2, replace=False)
        starts.append(seen[rows])
    idx, flags, out = np.concatenate(starts).astype(np.int64), np.ascontiguousarray(due, dtype=np.uint8), np.empty(n, np.int8)
    code = _LIB.zr_jump_states(_ptr(lc, ctypes.c_double), n, float(lam), warmup, decode_window, w, fit_window or 0,
                               _ptr(flags, ctypes.c_uint8), _ptr(idx, ctypes.c_int64), len(idx), _ptr(out, ctypes.c_int8))
    return None if code != 0 else [None if s < 0 else s for s in out.tolist()]


_LABELS = (None, "trend", "range", "mixed")


def regime_labels(close: Sequence[float], look: int) -> Optional[List[Optional[str]]]:
    """strategy_lab.regime_labels on closes; None if unavailable."""
    if _LIB is None or look < 1 or not len(close):
        return None
    cl, out = np.array(close, dtype=float), np.empty(len(close), np.uint8)
    if not np.isfinite(cl).all() or _LIB.zr_regime_labels(_ptr(cl, ctypes.c_double), len(cl), look, _ptr(out, ctypes.c_uint8)) != 0:
        return None
    return [_LABELS[v] for v in out.tolist()]
