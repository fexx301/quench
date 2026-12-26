//! Sums, whatever order they were added in.
//!
//! Two compilers rarely add in the same order, and comparing two orders bit by bit is hard. But a sum does not depend on the order:
//! once its parts are known to be equal wires, the whole is equal too, and nothing has to be searched for. So this remembers what
//! every word is the sum of, and hands out the wires of a sum that exists instead of building it again.
//!
//! A proof relies on this file as it relies on `sym.rs`. The one fact kept here: each word in `of` and `built` always equals
//! (part * factor) + ... + constant, modulo two to its width.

use crate::aig::{Aig, Lit, FALSE, TRUE};
use std::collections::{BTreeMap, HashMap};
use std::rc::Rc;

/// The parts with their factors, sorted by wires and without zeros, and a constant.
pub type Terms = (Vec<(Rc<[Lit]>, u64)>, u64);

#[derive(Default)]
pub struct Sums {
    of: HashMap<Rc<[Lit]>, Rc<Terms>>,
    built: HashMap<Rc<Terms>, Rc<[Lit]>>,
    words: Vec<(Rc<[Lit]>, Rc<Terms>)>, // in the order they were built
}

pub enum Found {
    Wires(Vec<Lit>),
    New(Rc<Terms>),
}

/// A longer sum is a part of its own in the next one, or a loop that adds up a buffer would cost the square of its length.
const LONGEST: usize = 64;
const NONE: u32 = u32::MAX;

impl Sums {
    /// The sum of word * factor over `parts`, plus `constant`, down to the parts that are not sums themselves.
    fn terms(&mut self, width: usize, parts: &[(Vec<Lit>, u64)], mut constant: u64) -> Terms {
        let mask = if width == 64 { u64::MAX } else { (1 << width) - 1 };
        let mut all: BTreeMap<Rc<[Lit]>, u64> = BTreeMap::new();
        for (word, factor) in parts {
            debug_assert_eq!(word.len(), width);
            if word.iter().all(|&l| l <= TRUE) {
                let value = word.iter().enumerate().fold(0, |v, (i, &l)| v | (l as u64) << i);
                constant = constant.wrapping_add(value.wrapping_mul(*factor));
                continue;
            }
            // A word that is used before it is known to be a sum stands for itself from then on.
            let word: Rc<[Lit]> = word.as_slice().into();
            let terms = self.of.entry(word.clone()).or_insert_with(|| Rc::new((vec![(word, 1)], 0)));
            constant = constant.wrapping_add(terms.1.wrapping_mul(*factor));
            for (part, f) in &terms.0 {
                let total = all.entry(part.clone()).or_insert(0);
                *total = total.wrapping_add(f.wrapping_mul(*factor));
            }
        }
        (all.into_iter().map(|(part, f)| (part, f & mask)).filter(|t| t.1 != 0).collect(), constant & mask)
    }

    /// The same sum's wires, if it exists.
    pub fn find(&mut self, width: usize, parts: &[(Vec<Lit>, u64)], constant: u64) -> Found {
        let terms = self.terms(width, parts, constant);
        match (&terms.0[..], terms.1) {
            ([], constant) => Found::Wires((0..width).map(|i| (constant >> i & 1) as Lit).collect()),
            ([(part, 1)], 0) => Found::Wires(part.to_vec()),
            _ => match self.built.get(&terms) {
                Some(wires) => Found::Wires(wires.to_vec()),
                None => Found::New(Rc::new(terms)),
            },
        }
    }

    /// What the low 32 bits of a 64-bit word are the sum of, if the word is a sum.
    pub fn halves(&self, word: &[Lit]) -> Option<(Vec<(Vec<Lit>, u64)>, u64)> {
        let terms = self.of.get(word)?;
        Some((terms.0.iter().map(|(part, f)| (part[..32].to_vec(), *f)).collect(), terms.1))
    }

    /// `wires` are the sum `terms`, which `find` did not find.
    pub fn add(&mut self, terms: Rc<Terms>, wires: &[Lit]) {
        if wires.iter().all(|&l| l <= TRUE) {
            return;
        }
        let wires: Rc<[Lit]> = wires.into();
        let itself = || Rc::new((vec![(wires.clone(), 1)], 0));
        self.of.entry(wires.clone()).or_insert_with(|| if terms.0.len() > LONGEST { itself() } else { terms.clone() });
        self.built.insert(terms.clone(), wires.clone());
        self.words.push((wires, terms));
    }
}

/// Build the part of `old` that `root` depends on again inside `g`, which has the same inputs. `settle` sees every new gate, with its
/// place in the order, and may name an earlier wire that is known to equal it. When all parts of a sum have been built again and the
/// sum exists, its wires are used, and what only it needed is not built.
pub fn again<E>(old: &Aig, root: Lit, g: &mut Aig, mut settle: impl FnMut(&mut Aig, usize, Lit) -> Result<Option<Lit>, E>) -> Result<Lit, E> {
    let words = old.sums.as_ref().map_or(&[][..], |s| &s.words);
    let last = |bits: &[Lit]| bits.iter().map(|l| l >> 1).max().unwrap_or(0);
    let mut uses = vec![0u32; old.len()];
    let mut seen = vec![false; old.len()];
    let mut stack = vec![root >> 1];
    while let Some(v) = stack.pop() {
        uses[v as usize] += 1;
        if !old.is_gate(v) || std::mem::replace(&mut seen[v as usize], true) {
            continue;
        }
        stack.extend([old.a[v as usize] >> 1, old.b[v as usize] >> 1]);
    }
    // A sum only counts if the root needs all of its bits and parts anyway. Building the rest of it would make easy questions hard.
    let mut events: Vec<(u32, usize, bool)> = vec![]; // after which gate, which sum, whether it is complete then
    for (u, (bits, terms)) in words.iter().enumerate() {
        let parts = || terms.0.iter().flat_map(|(part, _)| part.iter());
        if bits.iter().chain(parts()).all(|l| !old.is_gate(l >> 1) || seen[(l >> 1) as usize]) {
            let ready = terms.0.iter().map(|(part, _)| last(part)).max().unwrap_or(0); // from where on it could exist: its parts do
            events.extend([(ready, u, false), (last(bits).max(ready), u, true)]);
        }
    }
    events.sort_unstable();
    let gates: Vec<u32> = (0..old.len() as u32).filter(|&v| seen[v as usize]).collect();

    let mut map = vec![NONE; old.len()];
    map[0] = FALSE;
    old.inputs.iter().zip(&g.inputs).for_each(|(&i, &j)| map[i as usize] = j << 1);
    let mut same: Vec<Lit> = (0..g.len() as u32).map(|v| v << 1).collect(); // by new gate: itself, or the wire it equals
    let mut waiting: HashMap<usize, Rc<Terms>> = HashMap::new();
    let mut events = events.into_iter().peekable();
    for at in 0..=gates.len() {
        let v = gates.get(at).copied().unwrap_or(NONE);
        while let Some((_, u, complete)) = events.next_if(|e| e.0 < v) {
            // None for a wire that was not built because the sum it was for exists.
            let wires = |word: &[Lit]| word.iter().map(|&l| Some(map[(l >> 1) as usize]).filter(|&w| w != NONE).map(|w| w ^ (l & 1))).collect::<Option<Vec<Lit>>>();
            let (bits, terms) = &words[u];
            let sums = g.sums.as_mut().expect("a circuit with sums is built again with them");
            if complete {
                if let (Some(terms), Some(bits)) = (waiting.remove(&u), wires(bits)) {
                    sums.add(terms, &bits);
                }
                continue;
            }
            let Some(parts) = terms.0.iter().map(|(part, f)| wires(part).map(|part| (part, *f))).collect::<Option<Vec<_>>>() else { continue };
            match sums.find(bits.len(), &parts, terms.1) {
                Found::New(terms) => {
                    waiting.insert(u, terms);
                }
                Found::Wires(found) => {
                    for (&l, &now) in bits.iter().zip(&found) {
                        let b = (l >> 1) as usize;
                        if map[b] != NONE {
                            continue;
                        }
                        map[b] = now ^ (l & 1);
                        if uses[b] == 0 {
                            continue; // a sum around this one existed, so what only this one needs was let go already
                        }
                        let mut free = vec![old.a[b] >> 1, old.b[b] >> 1];
                        while let Some(f) = free.pop() {
                            uses[f as usize] -= 1;
                            if uses[f as usize] == 0 && map[f as usize] == NONE {
                                free.extend([old.a[f as usize] >> 1, old.b[f as usize] >> 1]);
                            }
                        }
                    }
                }
            }
        }
        if v == NONE || map[v as usize] != NONE || uses[v as usize] == 0 {
            continue;
        }
        let wire = |l: Lit| map[(l >> 1) as usize] ^ (l & 1);
        let before = g.len();
        let w = g.and(wire(old.a[v as usize]), wire(old.b[v as usize]));
        map[v as usize] = if g.len() == before {
            same[(w >> 1) as usize] ^ (w & 1) // simplified, or built before
        } else {
            let now = settle(g, at, w)?.unwrap_or(w);
            same.push(now);
            now
        };
        if g.full {
            break; // meaningless from here on, and the caller will see it
        }
    }
    Ok(map[(root >> 1) as usize] ^ (root & 1))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// x + y or x - y, built gate by gate and written down, but without asking whether it exists.
    fn add(g: &mut Aig, x: &[Lit], y: &[Lit], minus: Lit) -> Vec<Lit> {
        let (mut carry, mut out) = (minus, vec![]);
        for (&p, &q) in x.iter().zip(y) {
            let q = q ^ minus;
            let half = g.xor(p, q);
            out.push(g.xor(half, carry));
            let (both, through) = (g.and(p, q), g.and(half, carry));
            carry = g.or(both, through);
        }
        let sums = g.sums.as_mut().unwrap();
        let terms = sums.terms(x.len(), &[(x.to_vec(), 1), (y.to_vec(), if minus == TRUE { u64::MAX } else { 1 })], 0);
        sums.add(Rc::new(terms), &out);
        out
    }

    fn gates_below(g: &Aig, root: Lit) -> usize {
        let (mut stack, mut seen) = (vec![root >> 1], std::collections::HashSet::new());
        while let Some(v) = stack.pop() {
            if g.is_gate(v) && seen.insert(v) {
                stack.extend([g.a[v as usize] >> 1, g.b[v as usize] >> 1]);
            }
        }
        seen.len()
    }

    /// Twelve inputs, and every gate knows its value for all 4096 of them.
    fn twelve(limit: usize) -> Aig {
        let mut g = Aig::with_sums(limit, 64);
        for i in 0..12 {
            let column: Vec<u64> = (0..64).map(|k| (0..64).fold(0, |c, b| c | ((k * 64 + b) >> i & 1) << b)).collect();
            g.input(&column);
        }
        g
    }

    fn values(g: &Aig, l: Lit) -> Vec<u64> {
        (0..64).map(|k| g.sim_word(l, k)).collect()
    }

    /// Building a random circuit again, with the equal wires merged, changes no output on any input. With sums there is less to merge.
    #[test]
    fn building_again_changes_nothing() {
        let mut seed = 0x9e37_79b9_7f4a_7c15u64;
        let mut rnd = move |n: usize| {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            (seed >> 11) as usize % n
        };
        let mut asked = [0; 2];
        for round in 0..10_000 {
            let mut g = twelve(1 << 20);
            let mut pool: Vec<Vec<Lit>> = (0..3).map(|i| (0..4).map(|b| g.inputs[4 * i + b] << 1).collect()).collect();
            for _ in 0..4 + rnd(12) {
                let [x, y] = [0; 2].map(|_| pool[rnd(pool.len())].clone());
                let bits = x.iter().zip(&y);
                let word = match rnd(8) {
                    0..=2 => add(&mut g, &x, &y, FALSE),
                    3 | 4 => add(&mut g, &x, &y, TRUE),
                    5 => bits.map(|(&p, &q)| g.and(p, q)).collect(),
                    // The same word from other gates, as the other program would have it.
                    _ => bits.map(|(&p, &q)| g.xor(p, q)).collect::<Vec<_>>().iter().zip(&y).map(|(&p, &q)| g.xor(p, q)).collect(),
                };
                pool.push(word);
            }
            // Of most words the root needs every bit, of others only a few.
            let mut root = FALSE;
            for _ in 0..1 + rnd(4) {
                for l in pool[rnd(pool.len())][..[4, 4, 1 + rnd(4)][rnd(3)]].to_vec() {
                    root = g.mux(l, root ^ 1, g.inputs[rnd(12)] << 1);
                }
            }
            for sums in [true, false] {
                if !sums {
                    g.sums.as_mut().unwrap().words.clear();
                }
                let mut h = twelve(1 << 20);
                let mut known: HashMap<Vec<u64>, Lit> = (0..13).map(|v| (values(&h, v << 1), v << 1)).collect();
                let built = again(&g, root, &mut h, |h, _, w| {
                    asked[sums as usize] += 1;
                    let table = values(h, w);
                    let not: Vec<u64> = table.iter().map(|v| !v).collect();
                    let equal = known.get(&table).copied().or(known.get(&not).map(|l| l ^ 1));
                    known.entry(table).or_insert(w);
                    Ok::<_, ()>(equal)
                });
                assert_eq!(values(&g, root), values(&h, built.unwrap()), "round {round}");
                assert!(h.len() - 13 <= gates_below(&g, root), "round {round} has more gates");
            }
        }
        assert!(asked[1] < asked[0], "{asked:?}");
    }
}
