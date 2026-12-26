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
    /// The sum of word * factor over `parts`, plus `constant`, if it exists.
    pub fn find(&mut self, width: usize, parts: &[(Vec<Lit>, u64)], mut constant: u64) -> Found {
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
        constant &= mask;
        let terms: Vec<_> = all.into_iter().map(|(part, f)| (part, f & mask)).filter(|t| t.1 != 0).collect();
        match &terms[..] {
            [] => return Found::Wires((0..width).map(|i| (constant >> i & 1) as Lit).collect()),
            [(part, 1)] if constant == 0 => return Found::Wires(part.to_vec()),
            _ => {}
        }
        let terms = Rc::new((terms, constant));
        match self.built.get(&terms) {
            Some(wires) => Found::Wires(wires.to_vec()),
            None => Found::New(terms),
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
    // From where on a sum could exist (its parts do), and the sum that a gate is a bit of.
    let ready: Vec<u32> = words.iter().map(|(_, terms)| terms.0.iter().map(|(part, _)| last(part)).max().unwrap_or(0)).collect();
    let mut owner = vec![NONE; if words.is_empty() { 0 } else { old.len() }];
    for (u, (bits, _)) in words.iter().enumerate() {
        bits.iter().map(|l| l >> 1).filter(|&v| v > ready[u]).for_each(|v| owner[v as usize] = u as u32);
    }
    // What is needed: gates by gates and the root, and a sum with all its bits and all its parts by any of its bits.
    let mut uses = vec![0u32; old.len()];
    let mut needed = vec![false; words.len()];
    let mut seen = vec![false; old.len()];
    let mut events: Vec<(u32, bool, usize)> = vec![]; // after which gate, whether the sum is complete then, which sum
    let mut stack = vec![root >> 1];
    while let Some(v) = stack.pop() {
        uses[v as usize] += 1;
        if !old.is_gate(v) || std::mem::replace(&mut seen[v as usize], true) {
            continue;
        }
        stack.extend([old.a[v as usize] >> 1, old.b[v as usize] >> 1]);
        let u = owner.get(v as usize).map_or(usize::MAX, |&u| if u == NONE { usize::MAX } else { u as usize });
        if u != usize::MAX && !std::mem::replace(&mut needed[u], true) {
            let (bits, terms) = &words[u];
            stack.extend(bits.iter().chain(terms.0.iter().flat_map(|(part, _)| part.iter())).map(|l| l >> 1));
            events.extend([(ready[u], false, u), (last(bits).max(ready[u]), true, u)]);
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
        while let Some((_, complete, u)) = events.next_if(|e| e.0 < v) {
            let wire = |l: Lit| map[(l >> 1) as usize] ^ (l & 1);
            let (bits, terms) = &words[u];
            let sums = g.sums.as_mut().expect("a circuit with sums is built again with them");
            if complete {
                if let Some(terms) = waiting.remove(&u) {
                    sums.add(terms, &bits.iter().map(|&l| wire(l)).collect::<Vec<_>>());
                }
                continue;
            }
            let parts: Vec<(Vec<Lit>, u64)> = terms.0.iter().map(|(part, f)| (part.iter().map(|&l| wire(l)).collect(), *f)).collect();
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
