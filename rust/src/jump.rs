//! Two-state statistical jump model, bar by bar: the Rust side of `core/quant/jump_model.py::online_bull_states`.
//! State at bar t uses bars <= t only.

use crate::sums::{np_mean, np_std};

type Row = [f64; 2];

pub struct Params<'a> {
    pub lam: f64,
    pub warmup: usize,
    pub decode_window: usize,
    pub w: usize,
    /// 0 = fit on everything up to the bar.
    pub fit_window: usize,
    /// 1 where the model is refitted.
    pub due: &'a [u8],
    /// numpy's two random starting rows for each refit, in bar order.
    pub starts: &'a [i64],
}

/// Rolling mean and volatility of the log returns, one row per bar after the first.
fn features(log_close: &[f64], w: usize) -> Vec<Row> {
    let r: Vec<f64> = log_close.windows(2).map(|p| p[1] - p[0]).collect();
    let mut buf = Vec::with_capacity(w);
    (0..r.len())
        .map(|i| {
            let win = &r[(i + 1).saturating_sub(w)..=i];
            [np_mean(win), np_std(win, &mut buf)]
        })
        .collect()
}

/// Column means over a set of rows, added in row order like numpy's axis-0 reduction.
fn mean_rows<'a>(rows: impl Iterator<Item = &'a Row>) -> Option<Row> {
    let (mut s, mut n) = ([0.0; 2], 0usize);
    for x in rows {
        s[0] += x[0];
        s[1] += x[1];
        n += 1;
    }
    (n > 0).then(|| [s[0] / n as f64, s[1] / n as f64])
}

fn cost(x: &Row, theta: &[Row; 2]) -> Row {
    let d = |t: &Row| {
        let (a, b) = (x[0] - t[0], x[1] - t[1]);
        a * a + b * b
    };
    [d(&theta[0]), d(&theta[1])]
}

/// Cheapest state path (squared distance plus `lam` per switch). `states` receives the path.
fn decode(x: &[Row], theta: &[Row; 2], lam: f64, back: &mut Vec<[u8; 2]>, states: &mut Vec<u8>) {
    back.clear();
    back.push([0, 0]);
    let mut dp = cost(&x[0], theta);
    for row in &x[1..] {
        // ties go to state 0, as argmin does
        let (from1_to0, from0_to1) = (dp[1] + lam, dp[0] + lam);
        let b0 = u8::from(from1_to0 < dp[0]);
        let b1 = u8::from(dp[1] < from0_to1);
        let c = cost(row, theta);
        dp = [
            if b0 == 1 { from1_to0 } else { dp[0] } + c[0],
            if b1 == 1 { dp[1] } else { from0_to1 } + c[1],
        ];
        back.push([b0, b1]);
    }
    states.clear();
    states.resize(x.len(), 0);
    let mut s = u8::from(dp[1] < dp[0]);
    for t in (0..x.len()).rev() {
        states[t] = s;
        s = back[t][s as usize];
    }
}

/// Writes 1 (bull), 0 (bear) or -1 (no state yet) per bar. `None` if the inputs are inconsistent.
pub fn online_bull_states(log_close: &[f64], p: &Params, out: &mut [i8]) -> Option<()> {
    let n = log_close.len();
    if out.len() != n || p.due.len() != n || p.w == 0 || p.decode_window == 0 {
        return None;
    }
    out.fill(-1);
    let f = features(log_close, p.w);
    let mut starts = p.starts.as_chunks::<2>().0.iter();
    let mut fitted: Option<([Row; 2], Row, Row, u8)> = None;
    let (mut x, mut back, mut states, mut prev) = (Vec::new(), Vec::new(), Vec::new(), Vec::new());
    let scale = |rows: &[Row], mu: &Row, sd: &Row, x: &mut Vec<Row>| {
        x.clear();
        x.extend(rows.iter().map(|r| [(r[0] - mu[0]) / sd[0], (r[1] - mu[1]) / sd[1]]));
    };
    // the feature row of bar t is f[t - 1]
    for t in p.warmup.max(1)..n {
        if p.due[t] != 0 {
            let from = if p.fit_window > 0 { t.saturating_sub(p.fit_window) } else { 0 };
            let raw = &f[from..t];
            let mu = mean_rows(raw.iter())?;
            let sq: Vec<Row> = raw.iter().map(|r| [(r[0] - mu[0]).powi(2), (r[1] - mu[1]).powi(2)]).collect();
            let var = mean_rows(sq.iter())?;
            let sd = [var[0].sqrt() + 1e-12, var[1].sqrt() + 1e-12];
            scale(raw, &mu, &sd, &mut x);
            let s = starts.next()?;
            let row = |i: i64| usize::try_from(i).ok().and_then(|i| x.get(i).copied());
            let mut theta = [row(s[0])?, row(s[1])?];
            prev.clear();
            prev.resize(x.len(), 0u8);
            for _ in 0..20 {
                decode(&x, &theta, p.lam, &mut back, &mut states);
                if states == prev {
                    break;
                }
                std::mem::swap(&mut prev, &mut states);
                for (j, centroid) in theta.iter_mut().enumerate() {
                    let members = x.iter().zip(&prev).filter(|(_, s)| **s as usize == j).map(|(r, _)| r);
                    if let Some(m) = mean_rows(members) {
                        *centroid = m;
                    }
                }
            }
            let bull = u8::from(theta[1][0] > theta[0][0]);
            out[t] = i8::from(*prev.last()? == bull);
            fitted = Some((theta, mu, sd, bull));
        } else if let Some((theta, mu, sd, bull)) = &fitted {
            scale(&f[t.saturating_sub(p.decode_window)..t], mu, sd, &mut x);
            decode(&x, theta, p.lam, &mut back, &mut states);
            out[t] = i8::from(*states.last()? == *bull);
        }
    }
    Some(())
}
