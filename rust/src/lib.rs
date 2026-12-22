//! ZILLERS hot loops behind a plain C interface, loaded by `core/quant/rustcore.py` through ctypes.
//!
//! The Python versions stay the reference and the automatic fallback. Every function here must return exactly
//! what Python returns (`tests/test_rust_core.py`). No function places orders, reads files or uses the network.
//!
//! Return codes: >= 0 is a result, `ERR` means "not computed, use Python". A panic never crosses the boundary.

mod jump;
mod rng;
mod sums;

use std::panic::{AssertUnwindSafe, catch_unwind};
use std::slice::{from_raw_parts, from_raw_parts_mut};

const ERR: i64 = -1;

fn guard(f: impl FnOnce() -> Option<i64>) -> i64 {
    catch_unwind(AssertUnwindSafe(f)).ok().flatten().unwrap_or(ERR)
}

/// # Safety
/// `p` must point to `n` readable values.
unsafe fn input<'a, T>(p: *const T, n: usize) -> Option<&'a [T]> {
    // SAFETY: the caller guarantees `n` values behind a non-null pointer.
    (!p.is_null() && n > 0).then(|| unsafe { from_raw_parts(p, n) })
}

fn wide(hi: u64, lo: u64) -> u128 {
    (u128::from(hi) << 64) | u128::from(lo)
}

#[unsafe(no_mangle)]
pub extern "C" fn zr_abi_version() -> i64 {
    2
}

/// Shuffles `a` in place exactly like `numpy.random.Generator.shuffle`. Used by the loader's self-check.
///
/// # Safety
/// `a` must point to `n` writable values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn zr_shuffle(a: *mut f64, n: usize, sh: u64, sl: u64, ih: u64, il: u64) -> i64 {
    guard(|| {
        if a.is_null() || n == 0 || n >= u32::MAX as usize {
            return None;
        }
        // SAFETY: checked non-null; the caller guarantees `n` writable values.
        rng::Pcg64::new(wide(sh, sl), wide(ih, il)).shuffle(unsafe { from_raw_parts_mut(a, n) });
        Some(0)
    })
}

/// Sequential permutation test (Besag and Clifford 1991): draws random orderings of `votes` until `stop_hits` of
/// them have an edge of at least `actual`, or `max_draws` are used. Returns the hits; `draws` gets the orderings used.
///
/// # Safety
/// `votes` and `fwd` must each point to `n` values, `draws` to one writable value.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn zr_significance(
    votes: *const f64, fwd: *const f64, n: usize, max_draws: usize, stop_hits: usize, active: f64, actual: f64,
    sh: u64, sl: u64, ih: u64, il: u64, draws: *mut u64,
) -> i64 {
    guard(|| {
        if draws.is_null() {
            return None;
        }
        // SAFETY: the caller guarantees `n` values in each array.
        let (votes, fwd) = unsafe { (input(votes, n)?, input(fwd, n)?) };
        if n >= u32::MAX as usize {
            return None;
        }
        let mut rng = rng::Pcg64::new(wide(sh, sl), wide(ih, il));
        let (mut perm, mut edge) = (vec![0.0; n], vec![0.0; n]);
        let (mut hits, mut used) = (0, 0);
        while used < max_draws && hits < stop_hits {
            perm.copy_from_slice(votes);
            rng.shuffle(&mut perm);
            for ((e, p), r) in edge.iter_mut().zip(&perm).zip(fwd) {
                *e = p * r;
            }
            hits += usize::from(sums::np_sum(&edge) / active >= actual);
            used += 1;
        }
        // SAFETY: checked non-null; the caller guarantees one writable value.
        unsafe { draws.write(used as u64) };
        i64::try_from(hits).ok()
    })
}

/// Jump-model regime per bar into `out`: 1 bull, 0 bear, -1 no state yet.
///
/// # Safety
/// `log_close`, `due` and `out` must hold `n` values, `starts` must hold `n_starts`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn zr_jump_states(
    log_close: *const f64, n: usize, lam: f64, warmup: usize, decode_window: usize, w: usize, fit_window: usize,
    due: *const u8, starts: *const i64, n_starts: usize, out: *mut i8,
) -> i64 {
    guard(|| {
        if out.is_null() {
            return None;
        }
        // SAFETY: the caller guarantees the lengths; `out` is separate memory.
        let (lc, due, starts, out) =
            unsafe { (input(log_close, n)?, input(due, n)?, input(starts, n_starts)?, from_raw_parts_mut(out, n)) };
        let p = jump::Params { lam, warmup, decode_window, w, fit_window, due, starts };
        jump::online_bull_states(lc, &p, out).map(|()| 0)
    })
}

/// Market regime per bar into `out`: 0 none, 1 trend, 2 range, 3 mixed (`strategy_lab.regime_labels`).
///
/// # Safety
/// `close` and `out` must each hold `n` values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn zr_regime_labels(close: *const f64, n: usize, look: usize, out: *mut u8) -> i64 {
    guard(|| {
        if out.is_null() || look == 0 {
            return None;
        }
        // SAFETY: the caller guarantees `n` values in each array; `out` is separate memory.
        let (cl, out) = unsafe { (input(close, n)?, from_raw_parts_mut(out, n)) };
        out.fill(0);
        let k = 2.0 / 51.0;
        let mut e50 = Vec::with_capacity(n);
        for (i, v) in cl.iter().enumerate() {
            e50.push(if i == 0 { *v } else { k * v + (1.0 - k) * e50[i - 1] });
        }
        for i in look.max(60)..n {
            let path = sums::py_sum((i - look + 1..=i).map(|j| (cl[j] - cl[j - 1]).abs()));
            let er = if path > 0.0 { (cl[i] - cl[i - look]).abs() / path } else { 0.0 };
            out[i] = if er > 0.35 && cl[i] > e50[i] && e50[i] > e50[i - 10] {
                1
            } else if er < 0.20 {
                2
            } else {
                3
            };
        }
        Some(0)
    })
}
