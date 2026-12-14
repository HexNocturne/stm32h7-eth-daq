// Population statistics over a complete batch, including any signal movement.
pub const COUNT: u32 = 50;
#[derive(Default)]
pub struct Batch {
    sum: u32,
    squares: u64,
    low: u16,
    high: u16,
    count: u32,
}
#[derive(Clone, Copy)]
pub struct Reading {
    pub seq: u16,
    pub code: u32,
    pub peak: u16,
    pub rms_uv: u64,
    pub gap_us: u64,
}
impl Batch {
    pub fn add(&mut self, x: u16) {
        if self.count == 0 || x < self.low {
            self.low = x;
        }
        self.high = self.high.max(x);
        self.count += 1;
        self.sum += u32::from(x);
        self.squares += u64::from(x).pow(2);
    }
    pub fn finish(self, seq: u16, gap_us: u64) -> Reading {
        assert_eq!(self.count, COUNT);
        let n = u64::from(COUNT);
        let variance = n * self.squares - u64::from(self.sum).pow(2);
        let divisor = n * 65535;
        Reading {
            seq,
            code: (self.sum + COUNT / 2) / COUNT,
            peak: self.high - self.low,
            rms_uv: (variance.isqrt() * 3_300_000 + divisor / 2) / divisor,
            gap_us,
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    fn alternate(a: u16, b: u16) -> Reading {
        let mut samples = Batch::default();
        for i in 0..COUNT {
            samples.add(if i % 2 == 0 { a } else { b })
        }
        samples.finish(65535, 1234)
    }
    #[test]
    fn stationary() {
        for val in [0, 1, 32768, 65535] {
            let s = alternate(val, val);
            assert_eq!(
                (s.code, s.peak, s.rms_uv, s.gap_us, s.seq),
                (val as u32, 0, 0, 1234, 65535)
            )
        }
    }
    #[test]
    fn full_span() {
        let s = alternate(0, 65535);
        assert_eq!((s.code, s.peak, s.rms_uv), (32768, 65535, 1650000))
    }
    #[test]
    fn one_lsb() {
        let s = alternate(32000, 32001);
        assert_eq!(s.rms_uv, 25)
    }
}
