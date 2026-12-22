//! Float summation in the exact order numpy and CPython use, so results are equal bit for bit.

/// numpy's pairwise summation of a contiguous f64 array (`np.sum`, `np.mean`, `np.std` along the last axis).
pub fn np_sum(a: &[f64]) -> f64 {
    let n = a.len();
    if n < 8 {
        return a.iter().fold(0.0, |s, v| s + v);
    }
    if n <= 128 {
        let mut r = [a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]];
        let body = n - n % 8;
        for chunk in a[8..body].as_chunks::<8>().0 {
            for (acc, v) in r.iter_mut().zip(chunk) {
                *acc += v;
            }
        }
        let mut res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        for v in &a[body..] {
            res += v;
        }
        return res;
    }
    let mut half = n / 2;
    half -= half % 8;
    np_sum(&a[..half]) + np_sum(&a[half..])
}

pub fn np_mean(a: &[f64]) -> f64 {
    np_sum(a) / a.len() as f64
}

/// Population standard deviation (`np.std`, ddof = 0). `buf` avoids an allocation per call.
pub fn np_std(a: &[f64], buf: &mut Vec<f64>) -> f64 {
    let mean = np_mean(a);
    buf.clear();
    buf.extend(a.iter().map(|v| (v - mean) * (v - mean)));
    (np_sum(buf) / a.len() as f64).sqrt()
}

/// CPython 3.12+ `sum()` of floats: Neumaier compensated summation.
pub fn py_sum(values: impl Iterator<Item = f64>) -> f64 {
    let (mut total, mut comp) = (0.0f64, 0.0f64);
    for x in values {
        let t = total + x;
        if total.abs() >= x.abs() {
            comp += (total - t) + x;
        } else {
            comp += (x - t) + total;
        }
        total = t;
    }
    if comp != 0.0 && comp.is_finite() { total + comp } else { total }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compensated_sum_keeps_the_small_term() {
        assert_eq!(py_sum([1e16, 1.0, -1e16].into_iter()), 1.0);
        assert_eq!(py_sum(std::iter::empty()), 0.0);
    }

    #[test]
    fn pairwise_sum_is_exact_on_integers() {
        for n in [0usize, 1, 7, 8, 9, 127, 128, 129, 1000, 5759] {
            let a: Vec<f64> = (0..n).map(|i| i as f64).collect();
            assert_eq!(np_sum(&a), (n * n.saturating_sub(1) / 2) as f64);
        }
    }
}
