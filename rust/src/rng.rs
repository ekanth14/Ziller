//! numpy's `default_rng` stream: PCG64 (XSL-RR 128/64) with the buffered 32-bit draws and masked bounds that
//! `Generator.permutation` uses. The seed state comes from numpy itself, so only the stream is reproduced here.

const MULTIPLIER: u128 = 0x2360_ED05_1FC6_5DA4_4385_DF64_9FCC_F645;

pub struct Pcg64 {
    state: u128,
    inc: u128,
    spare: Option<u32>,
}

impl Pcg64 {
    pub fn new(state: u128, inc: u128) -> Self {
        Self { state, inc, spare: None }
    }

    fn next_u64(&mut self) -> u64 {
        self.state = self.state.wrapping_mul(MULTIPLIER).wrapping_add(self.inc);
        let folded = (self.state >> 64) as u64 ^ self.state as u64;
        folded.rotate_right((self.state >> 122) as u32)
    }

    /// numpy hands out the low half of a 64-bit draw first and keeps the high half for the next call.
    fn next_u32(&mut self) -> u32 {
        if let Some(high) = self.spare.take() {
            return high;
        }
        let v = self.next_u64();
        self.spare = Some((v >> 32) as u32);
        v as u32
    }

    /// Uniform integer in `0..=max`, `max >= 1`: draw under a bit mask until the value fits.
    fn bounded(&mut self, max: u32) -> u32 {
        let mask = u32::MAX >> max.leading_zeros();
        loop {
            let v = self.next_u32() & mask;
            if v <= max {
                return v;
            }
        }
    }

    /// `Generator.shuffle` on a 1-D array.
    pub fn shuffle(&mut self, a: &mut [f64]) {
        for i in (1..a.len()).rev() {
            let j = self.bounded(i as u32) as usize;
            a.swap(i, j);
        }
    }
}
