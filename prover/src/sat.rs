//! A conflict-driven solver that reads the circuit directly and writes down why every fact holds.
//!
//! Each AND gate `v = a & b` stands for three clauses, `!v | a`, `!v | b` and `v | !a | !b`. They are never stored:
//! a clause is named by `gate * 4 + 0..2`, and anyone holding the circuit can write it out. A learned fact is a
//! "lemma", a clause with the list of earlier clauses that force it. Replaying that list needs no search.

use crate::aig::{Aig, Lit, FALSE, TRUE};
use std::collections::HashMap;
use std::time::Instant;

pub const NONE: u32 = u32::MAX;
/// Marks a clause name as a lemma number instead of a gate.
pub const LEMMA: u32 = 1 << 31;

#[derive(Default)]
pub struct Proof {
    lits: Vec<Lit>,
    hints: Vec<u32>,
    ends: Vec<(u32, u32)>,
}

impl Proof {
    pub fn len(&self) -> usize {
        self.ends.len()
    }
    fn start(&self, id: usize) -> (usize, usize) {
        if id == 0 { (0, 0) } else { (self.ends[id - 1].0 as usize, self.ends[id - 1].1 as usize) }
    }
    pub fn clause(&self, id: u32) -> &[Lit] {
        &self.lits[self.start(id as usize).0..self.ends[id as usize].0 as usize]
    }
    pub fn hints(&self, id: u32) -> &[u32] {
        &self.hints[self.start(id as usize).1..self.ends[id as usize].1 as usize]
    }
    fn add(&mut self, lits: &[Lit], hints: &[u32]) -> u32 {
        self.lits.extend_from_slice(lits);
        self.hints.extend_from_slice(hints);
        self.ends.push((self.lits.len() as u32, self.hints.len() as u32));
        self.ends.len() as u32 - 1
    }
    /// The lemmas that `ends` need, down to the single hint, and what `ends` are called now.
    fn tidy(&self, g: &Aig, ends: &[u32]) -> (Proof, Vec<u32>) {
        let (rough, ends) = self.trim(ends);
        let (mut out, mut c) = (Proof::default(), Checker::default());
        for id in 0..rough.len() as u32 {
            let hints = c.needed(g, rough.clause(id), rough.hints(id));
            c.add(g, rough.clause(id), &hints).expect("needed hints suffice");
            out.add(rough.clause(id), &hints);
        }
        let (out, ends) = out.trim(&ends);
        (out, ends)
    }

    /// Only the lemmas `ends` depend on, renumbered in order.
    fn trim(&self, ends: &[u32]) -> (Proof, Vec<u32>) {
        let mut need = vec![false; self.len()];
        ends.iter().for_each(|&id| need[id as usize] = true);
        for id in (0..self.len() as u32).rev() {
            if need[id as usize] {
                self.hints(id).iter().filter(|&h| h & LEMMA != 0).for_each(|h| need[(h ^ LEMMA) as usize] = true);
            }
        }
        let mut out = Proof::default();
        let mut new = vec![0; self.len()];
        for id in 0..self.len() as u32 {
            if need[id as usize] {
                let hints: Vec<u32> =
                    self.hints(id).iter().map(|&h| if h & LEMMA != 0 { LEMMA | new[(h ^ LEMMA) as usize] } else { h }).collect();
                new[id as usize] = out.add(self.clause(id), &hints);
            }
        }
        (out, ends.iter().map(|&id| new[id as usize]).collect())
    }
}

pub enum Answer {
    /// The assumptions cannot all be true. The lemma says so.
    Impossible(u32),
    /// They can: the value of every gate on such an input.
    Possible(Vec<bool>),
    GaveUp,
}

#[derive(Clone, Copy)]
struct Watch {
    lemma: u32,
    other: Lit,
}

#[derive(Default)]
pub struct Solver {
    val: Vec<i8>, // 1 true, -1 false, 0 unknown, by gate
    level: Vec<u32>,
    reason: Vec<u32>,
    pos: Vec<u32>,  // place on the trail
    unit: Vec<u32>, // the lemma that fixes this gate for good, or NONE
    fan: Vec<Vec<u32>>,
    watch: Vec<Vec<Watch>>,
    top: Vec<u32>, // highest gate in each lemma
    glue: Vec<u8>, // distinct decision levels in each lemma when learned; low is worth keeping
    trail: Vec<Lit>,
    lim: Vec<usize>,
    jlim: Vec<usize>,
    head: usize,
    jhead: usize,
    bound: u32,
    root_bound: u32,
    cone: Vec<u32>, // stamp of the last question this gate was part of
    stamp: u32,
    asked: Vec<u32>, // the gates that question named
    scoped: bool,    // follow only the gates the question depends on
    retired: Vec<bool>, // gates that equal an earlier wire. Only lemmas still mention them
    act: Vec<f32>,
    inc: f32,
    heap: Vec<u32>,
    at: Vec<u32>, // place in the heap plus one
    phase: Vec<bool>,
    seen: Vec<u8>,
    recent: usize, // first lemma not yet considered for deletion
    proof: Proof,
    pub conflicts: u64,
    end: Option<Instant>,
    pub effort: u64, // steps allowed in total: unlike time, the same on every machine
    pub steps: u64,
}

impl Solver {
    /// Gives up on everything once `end` has passed or `effort` steps are spent.
    pub fn new(end: Option<Instant>, effort: u64) -> Self {
        Solver { inc: 1.0, end, effort, ..Default::default() }
    }

    /// Forget one circuit and take up another within the same limits.
    fn restart(&mut self) {
        *self = Solver { conflicts: self.conflicts, steps: self.steps, ..Solver::new(self.end, self.effort) };
    }

    /// The newest gate turned out to equal another, so nothing will refer to it again.
    fn retire_newest(&mut self, g: &Aig) {
        let v = g.len() - 1;
        self.retired[v] = true;
        for l in [g.a[v], g.b[v]] {
            let gone = self.fan[(l >> 1) as usize].pop();
            debug_assert_eq!(gone, Some(v as u32));
        }
    }

    pub fn late(&self) -> bool {
        self.steps > self.effort || self.end.is_some_and(|t| Instant::now() > t)
    }

    fn grow(&mut self, g: &Aig) {
        let from = self.val.len();
        let n = g.len();
        if from == n {
            return;
        }
        self.val.resize(n, 0);
        self.level.resize(n, 0);
        self.reason.resize(n, NONE);
        self.pos.resize(n, 0);
        self.unit.resize(n, NONE);
        self.fan.resize(n, vec![]);
        self.watch.resize(2 * n, vec![]);
        self.act.resize(n, 0.0);
        self.at.resize(n, 0);
        self.phase.resize(n, false);
        self.seen.resize(n, 0);
        self.cone.resize(n, 0);
        self.retired.resize(n, false);
        for v in from.max(1)..n {
            if g.is_gate(v as u32) {
                self.fan[(g.a[v] >> 1) as usize].push(v as u32);
                self.fan[(g.b[v] >> 1) as usize].push(v as u32);
            }
        }
    }

    fn value(&self, l: Lit) -> i8 {
        let v = self.val[(l >> 1) as usize];
        if l & 1 == 1 { -v } else { v }
    }

    /// Write out the clause with this name.
    fn clause(&self, g: &Aig, name: u32, out: &mut Vec<Lit>) {
        out.clear();
        if name & LEMMA != 0 {
            out.extend_from_slice(self.proof.clause(name ^ LEMMA));
        } else {
            gate_clause(g, name, out);
        }
    }

    fn assign(&mut self, g: &Aig, l: Lit, reason: u32) {
        let v = (l >> 1) as usize;
        self.val[v] = if l & 1 == 1 { -1 } else { 1 };
        self.level[v] = self.lim.len() as u32;
        self.reason[v] = reason;
        self.pos[v] = self.trail.len() as u32;
        self.trail.push(l);
        if self.lim.is_empty() {
            // A fact that needs no assumption: give it a lemma of its own so later proofs can cite it.
            let mut c = vec![];
            self.clause(g, reason, &mut c);
            self.unit[v] = if c.len() == 1 {
                reason
            } else {
                let mut hints: Vec<u32> = c.iter().filter(|&&q| q != l).map(|&q| self.unit[(q >> 1) as usize]).collect();
                hints.push(reason);
                LEMMA | self.record(&[l], &hints, 1)
            };
        }
    }

    fn record(&mut self, lits: &[Lit], hints: &[u32], glue: u8) -> u32 {
        let id = self.proof.add(lits, hints);
        self.top.push(lits.iter().map(|l| l >> 1).max().unwrap_or(0));
        self.glue.push(glue);
        if lits.len() > 1 {
            self.watch[lits[0] as usize].push(Watch { lemma: id, other: lits[1] });
            self.watch[lits[1] as usize].push(Watch { lemma: id, other: lits[0] });
        }
        id
    }

    /// Follow forced consequences. Returns the name of a violated clause, or NONE.
    fn propagate(&mut self, g: &Aig) -> u32 {
        while self.head < self.trail.len() {
            let p = self.trail[self.head];
            self.head += 1;
            let v = p >> 1;
            if g.is_gate(v) {
                let (a, b) = (g.a[v as usize], g.b[v as usize]);
                if p & 1 == 0 {
                    for (x, k) in [(a, 0), (b, 1)] {
                        match self.value(x) {
                            1 => {}
                            0 => self.assign(g, x, v * 4 + k),
                            _ => return v * 4 + k,
                        }
                    }
                } else {
                    match (self.value(a), self.value(b)) {
                        (1, 1) => return v * 4 + 2,
                        (1, 0) => self.assign(g, b ^ 1, v * 4 + 2),
                        (0, 1) => self.assign(g, a ^ 1, v * 4 + 2),
                        _ => {}
                    }
                }
            }
            self.steps += (1 + self.fan[v as usize].len() + self.watch[(p ^ 1) as usize].len()) as u64;
            for i in 0..self.fan[v as usize].len() {
                let o = self.fan[v as usize][i];
                if o > self.bound {
                    break; // gates come in order, and later ones cannot matter to this question
                }
                if self.scoped && self.cone[o as usize] != self.stamp && !self.lim.is_empty() {
                    continue;
                }
                let (a, b) = (g.a[o as usize], g.b[o as usize]);
                let (x, y, k) = if a >> 1 == v { (a, b, 0) } else { (b, a, 1) };
                if self.value(x) < 0 {
                    match self.val[o as usize] {
                        -1 => {}
                        0 => self.assign(g, o << 1 | 1, o * 4 + k),
                        _ => return o * 4 + k,
                    }
                } else {
                    match (self.value(y), self.val[o as usize]) {
                        (1, 0) => self.assign(g, o << 1, o * 4 + 2),
                        (1, -1) => return o * 4 + 2,
                        (0, -1) => self.assign(g, y ^ 1, o * 4 + 2),
                        _ => {}
                    }
                }
            }
            let gone = p ^ 1; // this literal just became false
            let mut list = std::mem::take(&mut self.watch[gone as usize]);
            let (mut i, mut keep) = (0, 0);
            let mut conflict = NONE;
            'next: while i < list.len() {
                let w = list[i];
                i += 1;
                if self.glue[w.lemma as usize] == u8::MAX {
                    continue; // deleted
                }
                if self.value(w.other) > 0 || self.top[w.lemma as usize] > self.bound {
                    list[keep] = w;
                    keep += 1;
                    continue;
                }
                let s = self.proof.start(w.lemma as usize).0;
                let e = self.proof.ends[w.lemma as usize].0 as usize;
                if self.proof.lits[s] == gone {
                    self.proof.lits.swap(s, s + 1);
                }
                let first = self.proof.lits[s];
                if self.value(first) > 0 {
                    list[keep] = Watch { lemma: w.lemma, other: first };
                    keep += 1;
                    continue;
                }
                for j in s + 2..e {
                    if self.value(self.proof.lits[j]) >= 0 {
                        self.proof.lits.swap(s + 1, j);
                        self.watch[self.proof.lits[s + 1] as usize].push(Watch { lemma: w.lemma, other: first });
                        continue 'next;
                    }
                }
                list[keep] = Watch { lemma: w.lemma, other: first };
                keep += 1;
                if self.value(first) < 0 {
                    conflict = LEMMA | w.lemma;
                    while i < list.len() {
                        list[keep] = list[i];
                        keep += 1;
                        i += 1;
                    }
                } else {
                    self.assign(g, first, LEMMA | w.lemma);
                }
            }
            list.truncate(keep);
            list.append(&mut self.watch[gone as usize]);
            self.watch[gone as usize] = list;
            if conflict != NONE {
                return conflict;
            }
        }
        NONE
    }

    fn cancel(&mut self, to: usize) {
        if self.lim.len() <= to {
            return;
        }
        for &l in &self.trail[self.lim[to]..] {
            let v = (l >> 1) as usize;
            self.val[v] = 0;
            self.phase[v] = l & 1 == 0;
            if self.act[v] > 0.0 && self.at[v] == 0 {
                self.heap.push(v as u32);
                self.at[v] = self.heap.len() as u32;
                let last = self.heap.len() - 1;
                up(&mut self.heap, &mut self.at, &self.act, last);
            }
        }
        self.trail.truncate(self.lim[to]);
        self.jhead = self.jlim[to];
        self.lim.truncate(to);
        self.jlim.truncate(to);
        self.head = self.trail.len();
    }

    fn open(&mut self) {
        self.lim.push(self.trail.len());
        self.jlim.push(self.jhead);
    }

    fn bump(&mut self, v: u32) {
        self.act[v as usize] += self.inc;
        if self.act[v as usize] > 1e30 {
            self.act.iter_mut().for_each(|a| *a *= 1e-30);
            self.inc *= 1e-30;
        }
        if self.at[v as usize] > 0 {
            let place = self.at[v as usize] as usize - 1;
            up(&mut self.heap, &mut self.at, &self.act, place);
        }
    }

    /// Turn a violated clause into a new lemma. With `to_assumptions` it is phrased purely in terms of the decisions,
    /// otherwise it is the usual first point where the latest decision's consequences meet.
    fn explain(&mut self, g: &Aig, conflict: u32, to_assumptions: bool, keep: Option<Lit>) -> (Vec<Lit>, Vec<u32>, usize) {
        let now = self.lim.len() as u32;
        let (mut clause, mut out) = (vec![], vec![]);
        let mut used: Vec<(u32, u32)> = vec![];
        let mut units: Vec<u32> = vec![];
        let mut touched: Vec<u32> = vec![];
        self.clause(g, conflict, &mut clause);
        if let Some(k) = keep {
            clause.retain(|&q| q != k);
            out.push(k);
        }
        let (mut open, mut i) = (0i64, self.trail.len());
        loop {
            for &q in &clause {
                let v = q >> 1;
                if self.seen[v as usize] != 0 {
                    continue;
                }
                self.seen[v as usize] = 1;
                touched.push(v);
                if self.level[v as usize] == 0 {
                    units.push(self.unit[v as usize]);
                } else {
                    self.bump(v);
                    if to_assumptions || self.level[v as usize] == now { open += 1 } else { out.push(q) }
                }
            }
            if open == 0 {
                break;
            }
            loop {
                i -= 1;
                let v = self.trail[i] >> 1;
                if self.seen[v as usize] == 1 && self.level[v as usize] > 0 && (to_assumptions || self.level[v as usize] == now) {
                    break;
                }
            }
            let p = self.trail[i];
            let v = (p >> 1) as usize;
            open -= 1;
            if (to_assumptions && self.reason[v] == NONE) || (!to_assumptions && open == 0) {
                out.push(p ^ 1);
                if !to_assumptions {
                    break;
                }
                clause.clear();
                continue;
            }
            used.push((i as u32, self.reason[v]));
            self.clause(g, self.reason[v], &mut clause);
            clause.retain(|&q| q != p);
        }
        if !to_assumptions {
            // Drop literals already implied by the rest.
            let last = out.pop().unwrap();
            let mut kept = vec![last];
            for &q in &out {
                self.seen[(q >> 1) as usize] = 2; // in the clause
            }
            self.seen[(last >> 1) as usize] = 2;
            for &q in &out {
                let mut extra = vec![];
                if !self.implied(g, q ^ 1, &mut extra, &mut touched, 0) {
                    kept.push(q);
                }
                // Also cite what a failed attempt settled, because a later literal may rely on it.
                for v in extra {
                    if self.level[v as usize] == 0 { units.push(self.unit[v as usize]) } else { used.push((self.pos[v as usize], self.reason[v as usize])) }
                }
            }
            out = kept;
        }
        for v in touched {
            self.seen[v as usize] = 0;
        }
        used.sort_unstable();
        used.dedup();
        units.sort_unstable();
        units.dedup();
        units.extend(used.into_iter().map(|u| u.1));
        units.push(conflict);
        let mut back = 0;
        if !to_assumptions && out.len() > 1 {
            let m = (1..out.len()).max_by_key(|&k| self.level[(out[k] >> 1) as usize]).unwrap();
            out.swap(1, m);
            back = self.level[(out[1] >> 1) as usize] as usize;
        }
        (out, units, back)
    }

    /// Is this true literal forced by literals already in the clause? Marks: 2 in the clause, 3 forced, 4 not.
    fn implied(&mut self, g: &Aig, p: Lit, extra: &mut Vec<u32>, touched: &mut Vec<u32>, depth: u32) -> bool {
        let v = p >> 1;
        if self.reason[v as usize] == NONE || depth > 60 {
            return false;
        }
        let mut c = vec![];
        self.clause(g, self.reason[v as usize], &mut c);
        for q in c {
            let u = q >> 1;
            if u == v {
                continue;
            }
            if self.level[u as usize] == 0 {
                extra.push(u);
                continue;
            }
            match self.seen[u as usize] {
                2 | 3 => continue,
                4 => return false,
                _ => {
                    touched.push(u);
                    let ok = self.implied(g, q ^ 1, extra, touched, depth + 1);
                    self.seen[u as usize] = if ok { 3 } else { 4 };
                    if !ok {
                        return false;
                    }
                }
            }
        }
        extra.push(v);
        true
    }

    /// A gate that must be false although neither of its inputs is false yet. None left means the question is answered.
    fn unjustified(&mut self, g: &Aig) -> Option<u32> {
        while self.jhead < self.trail.len() {
            let p = self.trail[self.jhead];
            let v = p >> 1;
            let ours = v <= self.bound && (!self.scoped || self.cone[v as usize] == self.stamp) && !self.retired[v as usize];
            if p & 1 == 1 && ours && g.is_gate(v) && self.value(g.a[v as usize]) >= 0 && self.value(g.b[v as usize]) >= 0 {
                return Some(v);
            }
            self.jhead += 1;
        }
        None
    }

    /// Can all of `assume` be true at once? Gives up after `budget` conflicts.
    pub fn ask(&mut self, g: &Aig, assume: &[Lit], budget: u64) -> Answer {
        if assume.iter().any(|&l| assume.contains(&(l ^ 1))) {
            return Answer::Impossible(NONE); // by definition, so there is no lemma to cite
        }
        self.grow(g);
        self.cancel(0);
        self.bound = assume.iter().map(|l| l >> 1).max().unwrap_or(0);
        // Known facts may force gates that were out of range before.
        for o in self.root_bound + 1..=self.bound {
            if g.is_gate(o) && self.val[o as usize] == 0 {
                match (self.value(g.a[o as usize]), self.value(g.b[o as usize])) {
                    (-1, _) => self.assign(g, o << 1 | 1, o * 4),
                    (_, -1) => self.assign(g, o << 1 | 1, o * 4 + 1),
                    (1, 1) => self.assign(g, o << 1, o * 4 + 2),
                    _ => {}
                }
            }
        }
        self.root_bound = self.root_bound.max(self.bound);
        self.scoped = assume.iter().map(|l| l >> 1).eq(self.asked.iter().copied());
        assert!(self.propagate(g) == NONE, "a circuit always has a consistent assignment");
        self.jhead = self.trail.len(); // facts known for good hold on every input, so they need no justification
        let (mut left, mut spent, mut restart, mut round) = (budget, 0u64, 100u64, 1u64);
        loop {
            let conflict = self.propagate(g);
            if conflict != NONE {
                self.conflicts += 1;
                spent += 1;
                if self.lim.len() <= assume.len() {
                    let (lits, hints, _) = self.explain(g, conflict, true, None);
                    return Answer::Impossible(self.keep(g, &lits, &hints));
                }
                let (lits, hints, back) = self.explain(g, conflict, false, None);
                let mut levels: Vec<u32> = lits.iter().map(|l| self.level[(l >> 1) as usize]).collect();
                levels.sort_unstable();
                levels.dedup();
                self.cancel(back);
                let id = self.record(&lits, &hints, levels.len().min(250) as u8);
                self.assign(g, lits[0], LEMMA | id);
                self.inc /= 0.95;
                if left == 0 || (spent % 16 == 0 && self.late()) {
                    self.cancel(0);
                    return Answer::GaveUp;
                }
                left -= 1;
                restart -= 1;
                if spent == 2 && !self.scoped {
                    self.scope(g, assume); // not an easy one, so stop looking at the rest of the circuit
                }
                if restart == 0 {
                    round += 1;
                    restart = 100 * luby(round);
                    self.cancel(0);
                    self.forget();
                }
                continue;
            }
            let l = if self.lim.len() < assume.len() {
                let a = assume[self.lim.len()];
                match self.value(a) {
                    1 => {
                        self.open();
                        continue;
                    }
                    0 => a,
                    _ => {
                        let v = (a >> 1) as usize;
                        if self.level[v] == 0 {
                            return Answer::Impossible(self.unit[v] ^ LEMMA);
                        }
                        let r = self.reason[v];
                        assert!(r != NONE, "contradictory assumptions");
                        let (lits, hints, _) = self.explain(g, r, true, Some(a ^ 1));
                        return Answer::Impossible(self.keep(g, &lits, &hints));
                    }
                }
            } else {
                let Some(o) = self.unjustified(g) else {
                    self.steps += g.len() as u64;
                    let values = g.eval(|i| self.val[g.inputs[i] as usize] > 0);
                    assert!(assume.iter().all(|&a| values[(a >> 1) as usize] ^ (a & 1 == 1)), "solver returned a wrong model");
                    self.cancel(0);
                    return Answer::Possible(values);
                };
                let mut pick = NONE;
                if spent > 50 {
                    while let Some(&v) = self.heap.first() {
                        pop(&mut self.heap, &mut self.at, &self.act);
                        if self.val[v as usize] == 0 && v <= self.bound && self.cone[v as usize] == self.stamp {
                            pick = v << 1 | !self.phase[v as usize] as u32;
                            break;
                        }
                    }
                }
                if pick == NONE {
                    let (a, b) = (g.a[o as usize], g.b[o as usize]);
                    let (x, y) = (self.act[(a >> 1) as usize], self.act[(b >> 1) as usize]);
                    pick = if x > y || (x == y && a < b) { a ^ 1 } else { b ^ 1 };
                    debug_assert!(self.value(a) == 0 && self.value(b) == 0, "one known input would have settled the other");
                }
                pick
            };
            self.open();
            self.assign(g, l, NONE);
        }
    }

    fn scope(&mut self, g: &Aig, assume: &[Lit]) {
        let mut stack: Vec<u32> = assume.iter().map(|l| l >> 1).collect();
        self.asked.clone_from(&stack);
        self.scoped = true;
        self.stamp += 1;
        while let Some(v) = stack.pop() {
            self.steps += 1;
            if self.cone[v as usize] != self.stamp {
                self.cone[v as usize] = self.stamp;
                if g.is_gate(v) {
                    stack.push(g.a[v as usize] >> 1);
                    stack.push(g.b[v as usize] >> 1);
                }
            }
        }
    }

    /// Store a lemma about the assumptions and return to the ground level.
    fn keep(&mut self, g: &Aig, lits: &[Lit], hints: &[u32]) -> u32 {
        self.cancel(0);
        let id = self.record(lits, hints, 1);
        if lits.len() == 1 && self.value(lits[0]) == 0 {
            self.assign(g, lits[0], LEMMA | id);
        }
        id
    }

    /// Stop using long-winded lemmas. They stay in the proof log in case something was derived from them.
    fn forget(&mut self) {
        let n = self.proof.len();
        if n - self.recent < 8000 {
            return;
        }
        for id in self.recent..n - 2000 {
            if self.glue[id] > 5 {
                self.glue[id] = u8::MAX;
            }
        }
        self.recent = n - 2000;
    }
}

/// Simulation columns: the first ACTIVE decide which wires look alike, the rest collect fresh counterexamples until the
/// groups are formed again.
pub const ACTIVE: usize = 16;
const SPARE: usize = 8;

/// One rebuilding of a circuit, without wires that were proven equal to earlier ones.
#[derive(Default)]
pub struct Pass {
    /// Where in the old circuit's cone a new gate turned out to equal an earlier wire: position, gate, wire, and the lemmas
    /// for both directions (NONE where none is needed).
    pub merges: Vec<(u32, Lit, Lit, [u32; 2])>,
    pub proof: Proof,
    /// The lemma that the root is never true, if the search got there.
    pub end: Option<u32>,
}

pub enum Outcome {
    /// The smaller circuit and its root. FALSE means that it is never true.
    Reduced(Pass, Aig, Lit),
    /// An input, by position, that makes the root true.
    Possible(Vec<bool>),
    GaveUp,
}

/// The gates `root` depends on, without inputs, in order.
pub fn cone(g: &Aig, root: Lit) -> Vec<u32> {
    let mut seen = vec![false; g.len()];
    let mut stack = vec![root >> 1];
    while let Some(v) = stack.pop() {
        if g.is_gate(v) && !std::mem::replace(&mut seen[v as usize], true) {
            stack.push(g.a[v as usize] >> 1);
            stack.push(g.b[v as usize] >> 1);
        }
    }
    (0..g.len() as u32).filter(|&v| seen[v as usize]).collect()
}

/// Rebuild the circuit from the inputs up. Each new gate is compared with those that agreed with it on every simulated
/// input. If it can be proven equal to one, that one is used in its place from then on, so the C and the Rust grow
/// together and the last question is small. A checker repeats the rebuilding by itself and only needs the proofs.
pub fn reduce(solver: &mut Solver, old: &Aig, root: Lit, budget: u64) -> Outcome {
    solver.restart();
    let mut g = Aig::new(old.limit, ACTIVE + SPARE);
    let mut map = vec![FALSE; old.len()];
    for &i in &old.inputs {
        let from = i as usize * old.words;
        let mut columns = old.sim[from..from + ACTIVE].to_vec();
        columns.resize(ACTIVE + SPARE, 0);
        map[i as usize] = g.input(&columns);
    }
    let mut same: Vec<Lit> = (0..g.len() as u32).map(|v| v << 1).collect(); // by new gate: itself, or the wire it equals
    let mut leaders: Vec<u32> = g.inputs.clone();
    let mut groups: HashMap<u64, Vec<u32>> = HashMap::new();
    leaders.iter().for_each(|&u| groups.entry(signature(&g, u).0).or_default().push(u));
    let (mut fresh, mut slot, mut dice) = (0, 0, 0x2545_f491_4f6c_dd1du64);
    let mut pass = Pass::default();
    for (at, &v) in cone(old, root).iter().enumerate() {
        if at % 64 == 0 && solver.late() {
            return Outcome::GaveUp;
        }
        if fresh == SPARE {
            fresh = 0;
            for p in 0..SPARE {
                // The first half of the active columns keeps the ordinary inputs.
                let k = ACTIVE / 2 + slot % (ACTIVE / 2);
                (0..g.len()).for_each(|u| g.sim[u * g.words + k] = g.sim[u * g.words + ACTIVE + p]);
                slot += 1;
            }
            groups.clear();
            solver.steps += (leaders.len() * ACTIVE + SPARE * g.len()) as u64;
            leaders.iter().for_each(|&u| groups.entry(signature(&g, u).0).or_default().push(u));
        }
        let old_len = g.len();
        let wire = |l: Lit| map[(l >> 1) as usize] ^ (l & 1);
        let w = g.and(wire(old.a[v as usize]), wire(old.b[v as usize]));
        if g.full {
            return Outcome::GaveUp;
        }
        if g.len() == old_len {
            map[v as usize] = same[(w >> 1) as usize] ^ (w & 1); // simplified, or built before
            continue;
        }
        same.push(w);
        map[v as usize] = w;
        let new = w >> 1;
        let (key, inv, constant) = signature(&g, new);
        let x = w ^ inv; // looks false on pattern 0
        let agree = |g: &Aig, y: Lit, fresh: usize| (ACTIVE..ACTIVE + fresh).all(|k| g.sim_word(x, k) == g.sim_word(y, k));
        let candidates = if constant { vec![0] } else { groups.get(&key).cloned().unwrap_or_default() };
        let mut equal = None;
        for u in candidates.into_iter().take(4) {
            let y = u << 1 | if constant { 0 } else { signature(&g, u).1 };
            if !agree(&g, y, fresh) {
                continue;
            }
            let mut lemmas = [NONE; 2]; // x -> y, y -> x
            let mut open = false;
            for (k, pair) in [[x, y ^ 1], [x ^ 1, y]].into_iter().enumerate() {
                if y == FALSE && k == 1 {
                    continue; // nothing follows from false
                }
                let question = if y == FALSE { &pair[..1] } else { &pair[..] };
                match solver.ask(&g, question, budget) {
                    Answer::Impossible(id) => lemmas[k] = id,
                    Answer::GaveUp => open = true,
                    Answer::Possible(model) => {
                        // Keep it with 63 variations. One counterexample then rules out many wrong guesses.
                        open = true;
                        let inputs = g.inputs.len() as u64;
                        let words = g.eval_many(|i| {
                            let mut w = 0u64.wrapping_sub(model[g.inputs[i] as usize] as u64);
                            for _ in 0..3 {
                                dice ^= dice << 13;
                                dice ^= dice >> 7;
                                dice ^= dice << 17;
                                if (dice >> 20) % inputs <= 24 {
                                    w ^= 1 << (dice >> 58).max(1);
                                }
                            }
                            w
                        });
                        let k = ACTIVE + fresh.min(SPARE - 1);
                        words.into_iter().enumerate().for_each(|(u, w)| g.sim[u * g.words + k] = w);
                        fresh = (fresh + 1).min(SPARE);
                    }
                }
                if open {
                    break;
                }
            }
            if !open {
                equal = Some((y ^ inv, if inv == 0 { lemmas } else { [lemmas[1], lemmas[0]] }));
                break;
            }
        }
        if let Some((to, lemmas)) = equal {
            pass.merges.push((at as u32, w, to, lemmas));
            same[new as usize] = to;
            map[v as usize] = to;
            solver.retire_newest(&g);
        } else {
            leaders.push(new);
            groups.entry(key).or_default().push(new);
        }
    }
    let mut root = map[(root >> 1) as usize] ^ (root & 1);
    if root != FALSE {
        match solver.ask(&g, &[root], budget * 100) {
            Answer::Possible(model) => return Outcome::Possible(g.inputs.iter().map(|&i| model[i as usize]).collect()),
            Answer::Impossible(id) => {
                pass.end = Some(id);
                root = FALSE;
            }
            Answer::GaveUp => {}
        }
    }
    let used: Vec<u32> = pass.merges.iter().flat_map(|m| m.3).chain(pass.end).filter(|&id| id != NONE).collect();
    let (proof, used) = solver.proof.tidy(&g, &used);
    let mut used = used.into_iter();
    for id in pass.merges.iter_mut().flat_map(|m| m.3.iter_mut()).chain(pass.end.iter_mut()).filter(|id| **id != NONE) {
        *id = used.next().unwrap();
    }
    pass.proof = proof;
    Outcome::Reduced(pass, g, root)
}

/// Hash of a gate's simulated values up to inversion, whether it is inverted, and whether it never changed.
fn signature(g: &Aig, v: u32) -> (u64, u32, bool) {
    let inv = (g.sim[v as usize * g.words] & 1) as u32;
    let (mut h, mut any) = (0xcbf2_9ce4_8422_2325u64, 0);
    for k in 0..ACTIVE {
        let w = g.sim_word(v << 1 | inv, k);
        any |= w;
        h = (h ^ w).wrapping_mul(0x9e37_79b9_7f4a_7c15);
        h ^= h >> 29;
    }
    (h, inv, any == 0)
}

pub fn gate_clause(g: &Aig, name: u32, out: &mut Vec<Lit>) {
    let v = name >> 2;
    let (a, b) = (g.a[v as usize], g.b[v as usize]);
    match name & 3 {
        0 => out.extend([v << 1 | 1, a]),
        1 => out.extend([v << 1 | 1, b]),
        _ => out.extend([v << 1, a ^ 1, b ^ 1]),
    }
}

fn luby(mut i: u64) -> u64 {
    loop {
        let k = 64 - i.leading_zeros() as u64;
        if i == (1 << k) - 1 {
            return 1 << (k - 1);
        }
        i -= (1 << (k - 1)) - 1;
    }
}

fn up(heap: &mut [u32], at: &mut [u32], act: &[f32], mut i: usize) {
    while i > 0 {
        let p = (i - 1) / 2;
        if act[heap[i] as usize] <= act[heap[p] as usize] {
            break;
        }
        heap.swap(i, p);
        at[heap[i] as usize] = i as u32 + 1;
        i = p;
    }
    at[heap[i] as usize] = i as u32 + 1;
}

fn pop(heap: &mut Vec<u32>, at: &mut [u32], act: &[f32]) {
    let first = heap[0];
    at[first as usize] = 0;
    let last = heap.pop().unwrap();
    if heap.is_empty() {
        return;
    }
    heap[0] = last;
    let mut i = 0;
    loop {
        let (l, r) = (2 * i + 1, 2 * i + 2);
        let mut m = i;
        if l < heap.len() && act[heap[l] as usize] > act[heap[m] as usize] {
            m = l;
        }
        if r < heap.len() && act[heap[r] as usize] > act[heap[m] as usize] {
            m = r;
        }
        if m == i {
            break;
        }
        heap.swap(i, m);
        at[heap[i] as usize] = i as u32 + 1;
        i = m;
    }
    at[heap[i] as usize] = i as u32 + 1;
}

/// Replays lemmas. This is the whole trust in the solver: it only ever applies unit propagation along the hints.
#[derive(Default)]
pub struct Checker {
    lemmas: Vec<Lit>,
    ends: Vec<u32>,
    mark: Vec<u32>, // per literal: the step in which it was made true
    step: u32,
    buf: Vec<Lit>,
}

impl Checker {
    pub fn len(&self) -> u32 {
        self.ends.len() as u32
    }

    fn clause(&self, id: u32) -> Option<&[Lit]> {
        let e = *self.ends.get(id as usize)? as usize;
        Some(&self.lemmas[if id == 0 { 0 } else { self.ends[id as usize - 1] as usize }..e])
    }

    /// Whether lemma `id` says that `to` is true whenever `from` is. Some cases need no lemma.
    pub fn implies(&self, id: Option<u32>, from: Lit, to: Lit) -> bool {
        from == FALSE || to == TRUE || from == to
            || id.and_then(|id| self.clause(id)).is_some_and(|c| c.iter().all(|&l| l == from ^ 1 || (l == to && to != FALSE)))
    }

    /// Write out a hinted clause.
    fn read(&mut self, g: &Aig, h: u32) -> Result<(), &'static str> {
        self.buf.clear();
        if h & LEMMA != 0 {
            let id = h ^ LEMMA;
            let e = *self.ends.get(id as usize).ok_or("hint names a later lemma")? as usize;
            let s = if id == 0 { 0 } else { self.ends[id as usize - 1] as usize };
            self.buf.extend_from_slice(&self.lemmas[s..e]);
        } else {
            if h & 3 == 3 || (h >> 2) as usize >= g.len() || !g.is_gate(h >> 2) {
                return Err("hint names no gate");
            }
            gate_clause(g, h, &mut self.buf);
        }
        Ok(())
    }

    /// Assume the clause false, then follow the hinted clauses to a contradiction. Reports every hint that forced a wire
    /// (with that wire) or, last, contradicted one (with None).
    fn follow(&mut self, g: &Aig, lits: &[Lit], hints: &[u32], mut on: impl FnMut(usize, Option<Lit>)) -> Result<(), &'static str> {
        self.mark.resize(2 * g.len(), 0);
        self.step += 1;
        for &l in lits {
            *self.mark.get_mut((l ^ 1) as usize).ok_or("literal out of range")? = self.step;
        }
        for (i, &h) in hints.iter().enumerate() {
            self.read(g, h)?;
            let (mut free, mut open, mut sat) = (0, 0, false);
            for &q in &self.buf {
                if self.mark[(q ^ 1) as usize] != self.step {
                    sat |= self.mark[q as usize] == self.step;
                    if open == 0 || free != q {
                        open += 1;
                        free = q;
                    }
                }
            }
            if open == 0 {
                on(i, None);
                return Ok(());
            }
            if open == 1 && !sat {
                self.mark[free as usize] = self.step;
                on(i, Some(free));
            }
        }
        Err("hints do not force the lemma")
    }

    /// Accept the clause only if the hints force it and each of them does something, so that a proof has no idle parts.
    pub fn add(&mut self, g: &Aig, lits: &[Lit], hints: &[u32]) -> Result<(), &'static str> {
        let mut useful = 0;
        self.follow(g, lits, hints, |_, _| useful += 1)?;
        if useful != hints.len() {
            return Err("a hint does nothing");
        }
        self.lemmas.extend_from_slice(lits);
        self.ends.push(self.lemmas.len() as u32);
        Ok(())
    }

    /// The hints that matter, in order.
    fn needed(&mut self, g: &Aig, lits: &[Lit], hints: &[u32]) -> Vec<u32> {
        let mut steps = vec![];
        self.follow(g, lits, hints, |i, forced| steps.push((i, forced))).expect("the solver's own proof holds");
        let mut why: HashMap<Lit, usize> = HashMap::new(); // wire made true -> step that did it
        for (k, &(_, forced)) in steps.iter().enumerate() {
            if let Some(l) = forced {
                why.insert(l, k);
            }
        }
        let mut keep = vec![false; steps.len()];
        *keep.last_mut().unwrap() = true;
        for k in (0..steps.len()).rev() {
            if keep[k] {
                self.read(g, hints[steps[k].0]).unwrap();
                for &q in self.buf.iter().filter(|&&q| Some(q) != steps[k].1) {
                    if let Some(&j) = why.get(&(q ^ 1)) {
                        keep[j] = true;
                    }
                }
            }
        }
        steps.iter().zip(&keep).filter(|x| *x.1).map(|(s, _)| hints[s.0]).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Random small circuits: every answer is compared with trying all inputs, and every lemma is replayed.
    #[test]
    fn answers_match_brute_force_and_proofs_replay() {
        let mut seed = 0x9e37_79b9_7f4a_7c15u64;
        let mut rnd = move |n: usize| {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            (seed >> 21) as usize % n
        };
        let (mut never, mut merged) = (0, 0);
        for round in 0..600 {
            let (k, gates) = (3 + rnd(6), 10 + rnd(160));
            let mut g = Aig::new(1 << 20, ACTIVE);
            let mut wires = vec![];
            for _ in 0..k {
                // Few patterns, so that many wires look alike without being equal.
                let w: Vec<u64> = (0..ACTIVE).map(|_| if round % 3 == 0 { 0 } else { 1 << rnd(64) }).collect();
                wires.push(g.input(&w));
            }
            for _ in 0..gates {
                let recent = |n: usize, r: usize| if r % 4 == 0 { r % n } else { n - 1 - r % n.min(20) }; // deep circuits
                let (x, y) = (wires[recent(wires.len(), rnd(1 << 20))] ^ rnd(2) as u32, wires[recent(wires.len(), rnd(1 << 20))] ^ rnd(2) as u32);
                let w = if rnd(3) > 0 { g.xor(x, y) } else { g.and(x, y) };
                wires.push(w);
            }
            let mut s = Solver::new(None, u64::MAX);
            for _ in 0..12 {
                let (x, y) = (wires[rnd(wires.len())] ^ rnd(2) as u32, wires[rnd(wires.len())] ^ rnd(2) as u32);
                if x == y ^ 1 || x < 2 || y < 2 {
                    continue;
                }
                let real = (0..1usize << k).any(|row| {
                    let v = g.eval(|i| row >> i & 1 == 1);
                    [x, y].iter().all(|&l| v[(l >> 1) as usize] ^ (l & 1 == 1))
                });
                match s.ask(&g, &[x, y], u64::MAX) {
                    Answer::Possible(_) => assert!(real),
                    Answer::Impossible(id) => {
                        assert!(!real);
                        assert!(s.proof.clause(id).iter().all(|&l| l == x ^ 1 || l == y ^ 1));
                        let (p, ends) = s.proof.tidy(&g, &[id]);
                        let mut c = Checker::default();
                        for i in 0..p.len() as u32 {
                            c.add(&g, p.clause(i), p.hints(i)).unwrap();
                        }
                        assert!(ends == [p.len() as u32 - 1] && c.implies(Some(ends[0]), x, y ^ 1));
                    }
                    Answer::GaveUp => unreachable!(),
                }
            }
            // The whole question at once. Half of the time the root is made never true, in a way that has to be found out.
            let mut last = || wires[wires.len() - 1 - rnd(wires.len().min(12))];
            let (x, y, z) = (last(), last(), last());
            let root = if round % 2 == 0 {
                // x & (y ^ z) computed twice, the second time as (x & y) ^ (x & z)
                let odd = g.xor(y, z);
                let (one, two, three) = (g.and(x, odd), g.and(x, y), g.and(x, z));
                let other = g.xor(two, three);
                g.xor(one, other)
            } else {
                g.and(x, y ^ 1)
            };
            let real = (0..1usize << k).any(|row| g.eval(|i| row >> i & 1 == 1)[(root >> 1) as usize] ^ (root & 1 == 1));
            if root < 2 {
                continue;
            }
            match reduce(&mut s, &g, root, u64::MAX / 100) {
                Outcome::Possible(input) => {
                    let v = g.eval(|i| input[i]);
                    assert!(real && v[(root >> 1) as usize] ^ (root & 1 == 1));
                }
                Outcome::Reduced(pass, small, end) => {
                    assert!(!real && end == FALSE && small.len() <= g.len());
                    never += 1;
                    merged += pass.merges.len();
                }
                Outcome::GaveUp => unreachable!(),
            }
        }
        assert!(never > 200 && merged > 1000, "{never} {merged}");
    }

    #[test]
    fn checker_refuses_a_lemma_that_does_not_follow() {
        let mut g = Aig::new(100, 0);
        let (a, b) = (g.input(&[]), g.input(&[]));
        let x = g.and(a, b);
        let gate = (x >> 1) * 4;
        let mut c = Checker::default();
        assert!(c.add(&g, &[x], &[gate, gate + 1, gate + 2]).is_err());
        assert!(c.add(&g, &[a, x ^ 1], &[gate]).is_ok());
        assert!(c.add(&g, &[a, x ^ 1], &[gate + 2, gate]).is_err()); // true, but the first hint is idle
        assert!(c.add(&g, &[a], &[LEMMA | 7]).is_err());
        assert!(c.add(&g, &[a], &[4 * 99]).is_err());
        assert!(c.add(&g, &[2 * g.len() as u32], &[gate]).is_err());
        assert!(c.implies(Some(0), x, a) && !c.implies(Some(0), a, x) && !c.implies(Some(0), x, b));
        assert!(!c.implies(Some(0), x, FALSE) && !c.implies(None, x, a) && !c.implies(Some(9), x, a) && c.implies(None, FALSE, a));
    }
}
