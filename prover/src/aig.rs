//! Boolean circuits: two-input AND gates with optional inverters. Equal gates are built once, so logic that the C and
//! the Rust share becomes the same wire. Construction order is deterministic, which lets a checker rebuild the exact
//! circuit a proof talks about.

/// A wire: gate index times two, plus one when inverted. Gate 0 is the constant false.
pub type Lit = u32;
pub const FALSE: Lit = 0;
pub const TRUE: Lit = 1;
const INPUT: u32 = u32::MAX;

pub struct Aig {
    pub a: Vec<Lit>,
    pub b: Vec<Lit>,
    pub inputs: Vec<u32>, // gate index of each input
    pub limit: usize,
    /// Set once the limit is hit. The circuit is then meaningless and callers must stop.
    pub full: bool,
    table: Vec<u32>, // open-addressed hash of gates
    used: usize,
    /// Simulation: `words` 64-bit words per gate, so each gate remembers its value on 64 * words inputs.
    pub words: usize,
    pub sim: Vec<u64>,
    /// Gate requests so far, including repeats. Running out also sets `full`.
    pub work: u64,
    pub allowed: u64,
    /// Sums built so far. None for proofs of the first version, which speak about circuits without it.
    pub sums: Option<crate::sums::Sums>,
}

/// Several times what the hardest circuit within the gate limit has needed.
const MAX_WORK: u64 = 1 << 29;

impl Aig {
    pub fn new(limit: usize, words: usize) -> Self {
        Aig { a: vec![FALSE], b: vec![FALSE], inputs: vec![], limit, full: false, table: vec![0; 1 << 16], used: 0, words, sim: vec![0; words], work: 0, allowed: MAX_WORK, sums: None }
    }

    /// A circuit in which a sum that was built before, in any order, is not built again.
    pub fn with_sums(limit: usize, words: usize) -> Self {
        Aig { sums: Some(Default::default()), ..Self::new(limit, words) }
    }

    pub fn len(&self) -> usize {
        self.a.len()
    }

    pub fn is_gate(&self, v: u32) -> bool {
        v != 0 && self.a[v as usize] != INPUT
    }

    pub fn input(&mut self, values: &[u64]) -> Lit {
        let v = self.a.len() as u32;
        self.a.push(INPUT);
        self.b.push(self.inputs.len() as u32);
        self.inputs.push(v);
        if self.words > 0 {
            self.sim.extend_from_slice(&values[..self.words]);
        }
        v << 1
    }

    fn slot(&self, a: Lit, b: Lit) -> usize {
        let key = ((a as u64) << 32 | b as u64).wrapping_mul(0x9e37_79b9_7f4a_7c15);
        let mask = self.table.len() - 1;
        let mut i = (key >> 29) as usize & mask;
        loop {
            let v = self.table[i];
            if v == 0 || (self.a[v as usize] == a && self.b[v as usize] == b) {
                return i;
            }
            i = (i + 1) & mask;
        }
    }

    /// The inputs of the AND gate behind `x`, ignoring its inverter.
    fn gate(&self, x: Lit) -> Option<(Lit, Lit)> {
        let v = x >> 1;
        self.is_gate(v).then(|| (self.a[v as usize], self.b[v as usize]))
    }

    pub fn and(&mut self, mut a: Lit, mut b: Lit) -> Lit {
        self.work += 1;
        if self.work > self.allowed {
            self.full = true;
            return FALSE;
        }
        if a > b {
            std::mem::swap(&mut a, &mut b);
        }
        if a == FALSE || a == b ^ 1 {
            return FALSE;
        }
        if a == TRUE || a == b {
            return b;
        }
        // Look one level down. Every rule below is an identity of Boolean algebra.
        for (x, y) in [(a, b), (b, a)] {
            if let Some((p, q)) = self.gate(x) {
                if x & 1 == 0 {
                    if y == p ^ 1 || y == q ^ 1 {
                        return FALSE; // (p & q) & !p
                    }
                    if y == p || y == q {
                        return x; // (p & q) & p
                    }
                } else {
                    if y == p ^ 1 || y == q ^ 1 {
                        return y; // !(p & q) & !p
                    }
                    if y == p {
                        return self.and(q ^ 1, y); // !(p & q) & p
                    }
                    if y == q {
                        return self.and(p ^ 1, y);
                    }
                }
            }
        }
        if let (Some((p, q)), Some((r, s))) = (self.gate(a), self.gate(b)) {
            match (a & 1, b & 1) {
                (0, 0) => {
                    if p == r ^ 1 || p == s ^ 1 || q == r ^ 1 || q == s ^ 1 {
                        return FALSE;
                    }
                }
                (1, 1) => {
                    if (p == r && q == s ^ 1) || (p == s && q == r ^ 1) {
                        return p ^ 1; // !(p & q) & !(p & !q)
                    }
                    if (q == s && p == r ^ 1) || (q == r && p == s ^ 1) {
                        return q ^ 1;
                    }
                }
                (inv, _) => {
                    let ((p, q), (r, s), pos) = if inv == 1 { ((p, q), (r, s), b) } else { ((r, s), (p, q), a) };
                    if p == r ^ 1 || p == s ^ 1 || q == r ^ 1 || q == s ^ 1 {
                        return pos; // !(p & q) & (!p & s)
                    }
                    if p == r || p == s {
                        return self.and(q ^ 1, pos);
                    }
                    if q == r || q == s {
                        return self.and(p ^ 1, pos);
                    }
                }
            }
        }
        let i = self.slot(a, b);
        if self.table[i] != 0 {
            return self.table[i] << 1;
        }
        if self.a.len() >= self.limit {
            self.full = true;
            return FALSE;
        }
        let v = self.a.len() as u32;
        self.a.push(a);
        self.b.push(b);
        self.table[i] = v;
        self.used += 1;
        let w = self.words;
        if w > 0 {
            let (x, y) = ((a >> 1) as usize * w, (b >> 1) as usize * w);
            let (nx, ny) = (0u64.wrapping_sub((a & 1) as u64), 0u64.wrapping_sub((b & 1) as u64));
            for k in 0..w {
                let bits = (self.sim[x + k] ^ nx) & (self.sim[y + k] ^ ny);
                self.sim.push(bits);
            }
        }
        if self.used * 2 > self.table.len() {
            self.table = vec![0; self.table.len() * 2];
            for v in 1..self.a.len() as u32 {
                if self.is_gate(v) {
                    let i = self.slot(self.a[v as usize], self.b[v as usize]);
                    self.table[i] = v;
                }
            }
        }
        v << 1
    }

    pub fn or(&mut self, a: Lit, b: Lit) -> Lit {
        self.and(a ^ 1, b ^ 1) ^ 1
    }

    pub fn xor(&mut self, a: Lit, b: Lit) -> Lit {
        let x = self.and(a, b ^ 1);
        let y = self.and(a ^ 1, b);
        self.or(x, y)
    }

    pub fn mux(&mut self, c: Lit, a: Lit, b: Lit) -> Lit {
        if a == b {
            return a;
        }
        let x = self.and(c, a);
        let y = self.and(c ^ 1, b);
        self.or(x, y)
    }

    /// Value of every gate on one input assignment.
    pub fn eval(&self, input: impl Fn(usize) -> bool) -> Vec<bool> {
        let mut out = vec![false; self.a.len()];
        for v in 1..self.a.len() {
            out[v] = if self.a[v] == INPUT {
                input(self.b[v] as usize)
            } else {
                let at = |l: Lit| out[(l >> 1) as usize] ^ (l & 1 == 1);
                at(self.a[v]) && at(self.b[v])
            };
        }
        out
    }

    /// The same for 64 assignments at once.
    pub fn eval_many(&self, mut input: impl FnMut(usize) -> u64) -> Vec<u64> {
        let mut out = vec![0u64; self.a.len()];
        for v in 1..self.a.len() {
            out[v] = if self.a[v] == INPUT {
                input(self.b[v] as usize)
            } else {
                let at = |l: Lit| out[(l >> 1) as usize] ^ 0u64.wrapping_sub((l & 1) as u64);
                at(self.a[v]) & at(self.b[v])
            };
        }
        out
    }

    /// Replace simulation column `slot` with one input assignment, across every gate.
    pub fn set_pattern(&mut self, slot: usize, values: &[bool]) {
        let (k, bit) = (slot / 64, 1u64 << (slot % 64));
        for (v, &on) in values.iter().enumerate() {
            let w = &mut self.sim[v * self.words + k];
            *w = if on { *w | bit } else { *w & !bit };
        }
    }

    pub fn sim_word(&self, l: Lit, k: usize) -> u64 {
        self.sim[(l >> 1) as usize * self.words + k] ^ 0u64.wrapping_sub((l & 1) as u64)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every simplification rule must keep the function: compare against plain Boolean evaluation on all assignments.
    #[test]
    fn simplifications_preserve_the_function() {
        let mut seed = 0x1234_5678_9abc_def1u64;
        let mut rnd = |n: usize| {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            (seed >> 20) as usize % n
        };
        for _ in 0..3000 {
            let mut g = Aig::new(1 << 20, 0);
            let mut wires: Vec<(Lit, u16)> = vec![(FALSE, 0), (TRUE, 0xffff)];
            for k in 0..4 {
                let truth = (0..16u16).fold(0, |t, row| t | ((row >> k & 1) << row));
                wires.push((g.input(&[]), truth));
            }
            for _ in 0..30 {
                let ((x, tx), (y, ty)) = (wires[rnd(wires.len())], wires[rnd(wires.len())]);
                let (ix, iy) = (rnd(2) as u32, rnd(2) as u32);
                let flip = |t: u16, i: u32| if i == 1 { !t } else { t };
                wires.push((g.and(x ^ ix, y ^ iy), flip(tx, ix) & flip(ty, iy)));
            }
            for row in 0..16usize {
                let v = g.eval(|i| row >> i & 1 == 1);
                for &(l, truth) in &wires {
                    assert_eq!(v[(l >> 1) as usize] ^ (l & 1 == 1), truth >> row & 1 == 1);
                }
            }
        }
    }
}
