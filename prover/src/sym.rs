//! Runs WebAssembly on every input at once. Each value is a list of circuit wires instead of a number, and wherever two
//! paths meet they are merged into one state, so the work grows with the length of the code and not with the number of
//! paths through it.
//!
//! Two questions come up that a circuit cannot answer by itself: "can this path happen?" and "which addresses can this
//! be?". An `Oracle` answers them. Its answers are never trusted: if one were wrong, the wire `cut` would be true on the
//! input it missed, and a proof must show that `cut` is false on all of them.

use crate::aig::{Aig, Lit, FALSE, TRUE};
use crate::sums::Found;
use crate::wasm::{self, Module, Op, Res};
use std::collections::BTreeMap;
use std::rc::Rc;

pub trait Oracle {
    /// A value `word` can take while `when` holds, other than those in `found` (each with its equality wire).
    fn another(&mut self, g: &mut Aig, when: Lit, word: &[Lit], found: &[(Lit, u32)]) -> Res<Option<u32>>;
    fn possible(&mut self, g: &mut Aig, when: Lit) -> Res<bool>;
    /// Whether to consider every setting of a word's unknown bits instead of searching for the real ones.
    fn every(&mut self, g: &mut Aig, when: Lit, word: &[Lit]) -> Res<bool>;
}

#[derive(Clone, Debug)]
pub enum Word {
    Known(u64, u8),
    Wires(Rc<[Lit]>),
}
use Word::{Known, Wires};

impl Word {
    pub fn width(&self) -> usize {
        match self {
            Known(_, w) => *w as usize,
            Wires(b) => b.len(),
        }
    }
    pub fn bits(&self) -> Vec<Lit> {
        match self {
            Known(v, w) => (0..*w).map(|i| (v >> i & 1) as Lit).collect(),
            Wires(b) => b.to_vec(),
        }
    }
    pub fn from_bits(b: Vec<Lit>) -> Word {
        if b.iter().all(|&l| l <= TRUE) {
            Known(b.iter().enumerate().fold(0, |v, (i, &l)| v | (l as u64) << i), b.len() as u8)
        } else {
            Wires(b.into())
        }
    }
}

fn mask(w: u8) -> u64 {
    if w == 64 { u64::MAX } else { (1 << w) - 1 }
}
fn signed(v: u64, w: u8) -> i64 {
    if w == 64 { v as i64 } else { ((v << (64 - w)) as i64) >> (64 - w) }
}

/// The sum of word * factor over `parts`, plus `constant`. `build` makes its wires if no equal sum exists.
fn linear(g: &mut Aig, w: usize, parts: &[(&Word, u64)], constant: u64, build: impl FnOnce(&mut Aig) -> Vec<Lit>) -> Word {
    let Some(sums) = g.sums.as_mut() else { return Word::from_bits(build(g)) };
    let parts: Vec<(Vec<Lit>, u64)> = parts.iter().map(|(word, f)| (word.bits(), *f)).collect();
    Word::from_bits(match sums.find(w, &parts, constant) {
        Found::Wires(wires) => wires,
        Found::New(terms) => {
            let wires = build(g);
            if let Some(sums) = g.sums.as_mut() {
                sums.add(terms, &wires);
            }
            wires
        }
    })
}

const PAGE: u32 = 64;
type Page = [[Lit; 8]; PAGE as usize];

/// Bytes written so far, over the module's initial memory.
#[derive(Clone, Default)]
pub struct Memory(BTreeMap<u32, Rc<Page>>);

impl Memory {
    pub fn byte(&self, base: &[u8], at: u32) -> [Lit; 8] {
        match self.0.get(&(at / PAGE)) {
            Some(p) => p[(at % PAGE) as usize],
            None => known_byte(base[at as usize]),
        }
    }
    fn set(&mut self, base: &[u8], at: u32, v: [Lit; 8]) {
        let first = at / PAGE * PAGE;
        let page = self.0.entry(at / PAGE).or_insert_with(|| Rc::new(std::array::from_fn(|i| known_byte(base[first as usize + i]))));
        Rc::make_mut(page)[(at % PAGE) as usize] = v;
    }
    /// Touched addresses in a range, in order.
    pub fn touched(&self, from: u32, to: u32) -> Vec<u32> {
        self.0.range(from / PAGE..=to / PAGE).flat_map(|(p, _)| p * PAGE..(p + 1) * PAGE).filter(|a| (from..to).contains(a)).collect()
    }
}

fn known_byte(b: u8) -> [Lit; 8] {
    std::array::from_fn(|i| (b >> i & 1) as Lit)
}

#[derive(Clone)]
pub struct State {
    /// True on the inputs that reach this point.
    pub when: Lit,
    pub stack: Vec<Word>,
    locals: Vec<Word>,
    globals: Vec<Word>,
    pub mem: Memory,
}

struct Label {
    height: usize,
    arity: usize,
    states: Vec<State>,
}

pub struct Run<'a> {
    pub g: &'a mut Aig,
    pub oracle: &'a mut dyn Oracle,
    pub m: &'a Module,
    /// True on the inputs for which the oracle left something out.
    pub cut: Lit,
    active: Vec<u32>,
    steps: u64,
}

/// More work than any honest job needs. It keeps a hostile certificate from running a checker forever.
const MAX_STEPS: u64 = 60_000_000;

impl<'a> Run<'a> {
    pub fn new(g: &'a mut Aig, oracle: &'a mut dyn Oracle, m: &'a Module) -> Self {
        Run { g, oracle, m, cut: FALSE, active: vec![], steps: 0 }
    }

    pub fn start(&self, when: Lit) -> State {
        State {
            when,
            stack: vec![],
            locals: vec![],
            globals: self.m.globals.iter().map(|&(v, w)| Known(v, w)).collect(),
            mem: Memory::default(),
        }
    }

    pub fn write(&mut self, s: &mut State, at: u32, v: [Lit; 8]) {
        s.mem.set(&self.m.memory, at, v);
    }

    /// Call an exported function. None if no input returns from it.
    pub fn export(&mut self, name: &str, args: Vec<Word>, mut s: State) -> Res<Option<State>> {
        let f = *self.m.exports.get(name).ok_or("missing export")?;
        s.stack = args;
        self.call(f, s)
    }

    fn alive(&mut self, when: Lit) -> Res<bool> {
        if when <= TRUE {
            return Ok(when == TRUE);
        }
        let yes = self.oracle.possible(self.g, when)?;
        if !yes {
            self.cut = self.g.or(self.cut, when);
        }
        Ok(yes)
    }

    fn call(&mut self, f: u32, mut s: State) -> Res<Option<State>> {
        let m = self.m;
        let t = &m.types[*m.funcs.get(f as usize).ok_or("no such function")? as usize];
        let (locals, body) = &m.code[f as usize];
        if self.active.contains(&f) && !self.alive(s.when)? {
            return Ok(None); // recursion stops where no input can go deeper
        }
        if self.active.len() > 200 {
            return Err("calls nested too deeply".into());
        }
        let args = s.stack.split_off(s.stack.len().checked_sub(t.0.len()).ok_or("stack underflow")?);
        let (stack, outer) = (std::mem::take(&mut s.stack), std::mem::take(&mut s.locals));
        s.locals = args;
        s.locals.extend(locals.iter().map(|&w| Known(0, w)));
        self.active.push(f);
        let mut labels = vec![Label { height: 0, arity: t.1.len(), states: vec![] }];
        let end = self.seq(body, s, &mut labels)?;
        self.active.pop();
        if let Some(q) = end {
            self.branch(&mut labels, 0, q)?;
        }
        let mut states = labels.pop().unwrap().states;
        for q in &mut states {
            q.locals.clear();
        }
        Ok(self.merge(states).map(|mut q| {
            let results = std::mem::replace(&mut q.stack, stack);
            q.stack.extend(results);
            q.locals = outer;
            q
        }))
    }

    fn branch(&mut self, labels: &mut [Label], depth: u32, mut s: State) -> Res<()> {
        let i = labels.len().checked_sub(1 + depth as usize).ok_or("branch out of range")?;
        let l = &mut labels[i];
        let from = s.stack.len().checked_sub(l.arity).filter(|&k| k >= l.height).ok_or("stack underflow")?;
        s.stack.drain(l.height..from);
        l.states.push(s);
        Ok(())
    }

    fn merge(&mut self, states: Vec<State>) -> Option<State> {
        let mut it = states.into_iter().filter(|s| s.when != FALSE);
        let mut a = it.next()?;
        for b in it {
            let c = a.when;
            a.when = self.g.or(a.when, b.when);
            for (x, y) in [(&mut a.stack, &b.stack), (&mut a.locals, &b.locals), (&mut a.globals, &b.globals)] {
                for (p, q) in x.iter_mut().zip(y) {
                    if let Some(w) = pick(self.g, c, p, q) {
                        *p = w;
                    }
                }
            }
            for (&page, q) in &b.mem.0 {
                if let Some(p) = a.mem.0.get(&page) {
                    if Rc::ptr_eq(p, q) {
                        continue;
                    }
                }
                for i in 0..PAGE {
                    let at = page * PAGE + i;
                    let (x, y) = (a.mem.byte(&self.m.memory, at), q[i as usize]);
                    if x != y {
                        let v = std::array::from_fn(|k| self.g.mux(c, x[k], y[k]));
                        a.mem.set(&self.m.memory, at, v);
                    }
                }
            }
            for page in a.mem.0.keys().copied().collect::<Vec<_>>() {
                if b.mem.0.contains_key(&page) {
                    continue;
                }
                for at in page * PAGE..(page + 1) * PAGE {
                    let (x, y) = (a.mem.byte(&self.m.memory, at), known_byte(self.m.memory[at as usize]));
                    if x != y {
                        let v = std::array::from_fn(|k| self.g.mux(c, x[k], y[k]));
                        a.mem.set(&self.m.memory, at, v);
                    }
                }
            }
        }
        Some(a)
    }

    /// Every value a word can take here, each with the wire that says it does.
    fn values(&mut self, when: Lit, w: &Word) -> Res<Vec<(Lit, u32)>> {
        let bits = match w {
            Known(v, _) => return Ok(vec![(TRUE, *v as u32)]),
            Wires(b) => b.clone(),
        };
        let mut found: Vec<(Lit, u32)> = vec![];
        let unknown: Vec<usize> = (0..bits.len()).filter(|&i| bits[i] > TRUE).collect();
        if unknown.len() <= 9 && self.oracle.every(self.g, when, &bits)? {
            let fixed = bits.iter().enumerate().fold(0u32, |v, (i, &l)| v | ((l == TRUE) as u32) << i);
            for k in 0..1u32 << unknown.len() {
                let v = unknown.iter().enumerate().fold(fixed, |v, (j, &i)| v | (k >> j & 1) << i);
                let e = equals(self.g, &bits, v as u64);
                found.push((e, v));
            }
            return Ok(found);
        }
        while let Some(v) = self.oracle.another(self.g, when, &bits, &found)? {
            if found.len() >= 5000 {
                return Err("an address can take too many values".into());
            }
            let e = equals(self.g, &bits, v as u64);
            found.push((e, v));
        }
        let mut any = FALSE;
        for &(e, _) in &found {
            any = self.g.or(any, e);
        }
        let missed = self.g.and(when, any ^ 1);
        self.cut = self.g.or(self.cut, missed);
        Ok(found)
    }

    /// Inputs for which `bad` holds trap here. False if that is all of them.
    fn trap_if(&mut self, s: &mut State, bad: Lit) -> bool {
        s.when = self.g.and(s.when, bad ^ 1);
        s.when != FALSE
    }

    fn seq(&mut self, code: &[Op], mut s: State, labels: &mut Vec<Label>) -> Res<Option<State>> {
        for op in code {
            self.steps += 1;
            if s.mem.0.len() > 64 {
                self.g.work += s.mem.0.len() as u64 / 64; // big states are slower to copy and merge
            }
            if self.steps > MAX_STEPS || self.g.full {
                return Err("too large".into());
            }
            macro_rules! pop {
                () => {
                    s.stack.pop().ok_or("stack underflow")?
                };
            }
            match op {
                Op::LocalGet(i) => s.stack.push(s.locals.get(*i as usize).ok_or("no such local")?.clone()),
                Op::LocalSet(i) => *s.locals.get_mut(*i as usize).ok_or("no such local")? = pop!(),
                Op::LocalTee(i) => *s.locals.get_mut(*i as usize).ok_or("no such local")? = s.stack.last().ok_or("stack underflow")?.clone(),
                Op::GlobalGet(i) => s.stack.push(s.globals.get(*i as usize).ok_or("no such global")?.clone()),
                Op::GlobalSet(i) => *s.globals.get_mut(*i as usize).ok_or("no such global")? = pop!(),
                Op::Const(v, w) => s.stack.push(Known(*v, *w)),
                Op::Drop => {
                    pop!();
                }
                Op::Select => {
                    let (c, b, a) = (pop!(), pop!(), pop!());
                    let c = nonzero(self.g, &c);
                    let v = pick(self.g, c, &a, &b).unwrap_or(a);
                    s.stack.push(v);
                }
                Op::Unreachable => return Ok(None),
                Op::Br(d) => {
                    self.branch(labels, *d, s)?;
                    return Ok(None);
                }
                Op::Return => {
                    let outermost = labels.len() as u32 - 1;
                    self.branch(labels, outermost, s)?;
                    return Ok(None);
                }
                Op::BrIf(d) => {
                    let c = pop!();
                    let c = nonzero(self.g, &c);
                    let taken = self.g.and(s.when, c);
                    if taken != FALSE {
                        let mut q = s.clone();
                        q.when = taken;
                        self.branch(labels, *d, q)?;
                    }
                    s.when = self.g.and(s.when, c ^ 1);
                    if s.when == FALSE {
                        return Ok(None);
                    }
                }
                Op::BrTable(targets) => {
                    let v = pop!();
                    let (last, listed) = targets.split_last().unwrap();
                    if let Known(v, _) = v {
                        self.branch(labels, *listed.get(v as usize).unwrap_or(last), s)?;
                        return Ok(None);
                    }
                    let bits = v.bits();
                    let mut by: BTreeMap<u32, Lit> = BTreeMap::new();
                    let mut any = FALSE;
                    for (i, d) in listed.iter().enumerate() {
                        let e = equals(self.g, &bits, i as u64);
                        any = self.g.or(any, e);
                        let c = by.get(d).copied().unwrap_or(FALSE);
                        by.insert(*d, self.g.or(c, e));
                    }
                    let c = by.get(last).copied().unwrap_or(FALSE);
                    by.insert(*last, self.g.or(c, any ^ 1));
                    for (d, c) in by {
                        let when = self.g.and(s.when, c);
                        if when != FALSE {
                            let mut q = s.clone();
                            q.when = when;
                            self.branch(labels, d, q)?;
                        }
                    }
                    return Ok(None);
                }
                Op::Block { arity_in, arity_out, body } => {
                    labels.push(self.label(&s, *arity_in, *arity_out)?);
                    let end = self.seq(body, s, labels)?;
                    match self.close(end, labels)? {
                        Some(q) => s = q,
                        None => return Ok(None),
                    }
                }
                Op::If { arity_in, arity_out, then, other } => {
                    let c = pop!();
                    let c = nonzero(self.g, &c);
                    labels.push(self.label(&s, *arity_in, *arity_out)?);
                    for (c, body) in [(c, then), (c ^ 1, other)] {
                        let when = self.g.and(s.when, c);
                        if when != FALSE {
                            let mut q = s.clone();
                            q.when = when;
                            if let Some(q) = self.seq(body, q, labels)? {
                                self.branch(labels, 0, q)?;
                            }
                        }
                    }
                    match self.close(None, labels)? {
                        Some(q) => s = q,
                        None => return Ok(None),
                    }
                }
                Op::Loop { arity_in, arity_out, body } => {
                    let exit = self.label(&s, *arity_in, *arity_out)?;
                    let mut done = vec![];
                    let mut next = Some(s);
                    while let Some(q) = next {
                        labels.push(Label { height: exit.height, arity: *arity_in as usize, states: vec![] });
                        if let Some(mut q) = self.seq(body, q, labels)? {
                            let from = q.stack.len().checked_sub(exit.arity).filter(|&k| k >= exit.height).ok_or("stack underflow")?;
                            q.stack.drain(exit.height..from);
                            done.push(q);
                        }
                        let again = labels.pop().unwrap().states;
                        next = self.merge(again);
                        if let Some(q) = &next {
                            if !self.alive(q.when)? {
                                next = None;
                            }
                        }
                    }
                    match self.merge(done) {
                        Some(q) => s = q,
                        None => return Ok(None),
                    }
                }
                Op::Call(f) => match self.call(*f, s)? {
                    Some(q) => s = q,
                    None => return Ok(None),
                },
                Op::CallIndirect(t) => {
                    let Known(i, _) = pop!() else { return Err("computed call target".into()) };
                    let f = *self.m.table.get(&(i as u32)).ok_or("empty table entry")?;
                    if self.m.funcs.get(f as usize) != Some(t) {
                        return Err("indirect call type mismatch".into());
                    }
                    match self.call(f, s)? {
                        Some(q) => s = q,
                        None => return Ok(None),
                    }
                }
                Op::Load { bytes, width, signed, offset } => {
                    let a = pop!();
                    let places = self.values(s.when, &a)?;
                    let (places, out) = self.reach(&places, *offset, *bytes);
                    if !self.trap_if(&mut s, out) {
                        return Ok(None);
                    }
                    let mut v = vec![FALSE; *bytes as usize * 8];
                    for &(e, at) in &places {
                        for i in 0..*bytes {
                            let b = s.mem.byte(&self.m.memory, at + i);
                            for k in 0..8 {
                                let bit = self.g.and(e, b[k]);
                                let slot = &mut v[i as usize * 8 + k];
                                *slot = self.g.or(*slot, bit);
                            }
                        }
                    }
                    let fill = if *signed { *v.last().unwrap() } else { FALSE };
                    v.resize(*width as usize, fill);
                    s.stack.push(Word::from_bits(v));
                }
                Op::Store { bytes, offset } => {
                    let (v, a) = (pop!(), pop!());
                    let places = self.values(s.when, &a)?;
                    let (places, out) = self.reach(&places, *offset, *bytes);
                    if !self.trap_if(&mut s, out) {
                        return Ok(None);
                    }
                    let v = v.bits();
                    for (e, at) in places {
                        for i in 0..*bytes {
                            let new = std::array::from_fn(|k| v[i as usize * 8 + k]);
                            self.put(&mut s, e, at + i, new);
                        }
                    }
                }
                Op::MemorySize => s.stack.push(Known(self.m.memory.len() as u64 / 65536, 32)),
                Op::MemoryCopy | Op::MemoryFill => {
                    let (n, src, dst) = (pop!(), pop!(), pop!());
                    let copy = matches!(op, Op::MemoryCopy);
                    let lens = self.values(s.when, &n)?;
                    let to = self.values(s.when, &dst)?;
                    let from = if copy { self.values(s.when, &src)? } else { vec![] };
                    let size = self.m.memory.len() as u64;
                    let mut out = FALSE;
                    for &(en, n) in &lens {
                        for &(ea, at) in to.iter().chain(&from) {
                            if at as u64 + n as u64 > size {
                                let both = self.g.and(en, ea);
                                out = self.g.or(out, both);
                            }
                        }
                    }
                    if !self.trap_if(&mut s, out) {
                        return Ok(None);
                    }
                    let longest = lens.iter().map(|l| l.1).filter(|&n| n as u64 <= size).max().unwrap_or(0);
                    // One fixed length and place costs nothing much. Several of each multiply.
                    let fixed = lens.len() * to.len() * from.len().max(1) == 1;
                    if longest > 8192 && !fixed {
                        return Err("block copy too long".into());
                    }
                    let before = s.mem.clone();
                    let byte = src.bits();
                    for i in 0..longest {
                        let mut reach = FALSE;
                        for &(e, n) in &lens {
                            if n > i {
                                reach = self.g.or(reach, e);
                            }
                        }
                        let mut v: [Lit; 8] = if copy { [FALSE; 8] } else { std::array::from_fn(|k| byte[k]) };
                        for &(e, at) in &from {
                            if at as u64 + i as u64 >= size {
                                continue;
                            }
                            let b = before.byte(&self.m.memory, at + i);
                            for k in 0..8 {
                                let bit = self.g.and(e, b[k]);
                                v[k] = self.g.or(v[k], bit);
                            }
                        }
                        for &(e, at) in &to {
                            if (at as u64 + i as u64) < size {
                                let c = self.g.and(reach, e);
                                self.put(&mut s, c, at + i, v);
                            }
                        }
                    }
                }
                Op::Num(code) if !matches!(code, 0x45..=0x5a | 0x67..=0x8a | 0xa7 | 0xac | 0xad | 0xc0..=0xc4) => {
                    return Err(format!("floating point ({code:#x}) is not supported"));
                }
                Op::Num(code) => {
                    let b = pop!();
                    let v = if wasm::unary(*code) {
                        unary(self.g, *code, &b)
                    } else {
                        let a = pop!();
                        if let Some(bad) = division_trap(self.g, *code, &a, &b) {
                            if !self.trap_if(&mut s, bad) {
                                return Ok(None);
                            }
                        }
                        binary(self.g, *code, &a, &b)
                    };
                    s.stack.push(v);
                }
            }
        }
        Ok(Some(s))
    }

    fn label(&self, s: &State, arity_in: u32, arity_out: u32) -> Res<Label> {
        let height = s.stack.len().checked_sub(arity_in as usize).ok_or("stack underflow")?;
        Ok(Label { height, arity: arity_out as usize, states: vec![] })
    }

    fn close(&mut self, end: Option<State>, labels: &mut Vec<Label>) -> Res<Option<State>> {
        if let Some(q) = end {
            self.branch(labels, 0, q)?;
        }
        let states = labels.pop().unwrap().states;
        Ok(self.merge(states))
    }

    /// Split addresses into those inside memory and a wire for the rest, which trap.
    fn reach(&mut self, places: &[(Lit, u32)], offset: u32, bytes: u32) -> (Vec<(Lit, u32)>, Lit) {
        let (mut inside, mut out) = (vec![], FALSE);
        for &(e, at) in places {
            let first = at as u64 + offset as u64;
            if first + bytes as u64 <= self.m.memory.len() as u64 {
                inside.push((e, first as u32));
            } else {
                out = self.g.or(out, e);
            }
        }
        (inside, out)
    }

    fn put(&mut self, s: &mut State, c: Lit, at: u32, new: [Lit; 8]) {
        let old = s.mem.byte(&self.m.memory, at);
        let v = std::array::from_fn(|k| self.g.mux(c, new[k], old[k]));
        if v != old {
            s.mem.set(&self.m.memory, at, v);
        }
    }
}

/// `c ? a : b`, or None when that is `a` anyway.
fn pick(g: &mut Aig, c: Lit, a: &Word, b: &Word) -> Option<Word> {
    match (a, b) {
        (Known(x, _), Known(y, _)) if x == y => return None,
        (Wires(x), Wires(y)) if Rc::ptr_eq(x, y) => return None,
        _ => {}
    }
    if c == TRUE {
        return None;
    }
    if c == FALSE {
        return Some(b.clone());
    }
    let (x, y) = (a.bits(), b.bits());
    Some(Word::from_bits(x.iter().zip(&y).map(|(&p, &q)| g.mux(c, p, q)).collect()))
}

pub fn nonzero(g: &mut Aig, w: &Word) -> Lit {
    match w {
        Known(v, _) => (*v != 0) as Lit,
        Wires(b) => b.iter().fold(FALSE, |any, &l| g.or(any, l)),
    }
}

/// From the top bit down, because nearby addresses share their high bits.
pub fn equals(g: &mut Aig, bits: &[Lit], v: u64) -> Lit {
    bits.iter().enumerate().rev().fold(TRUE, |all, (i, &l)| g.and(all, l ^ 1 ^ (v >> i & 1) as Lit))
}

/// Sum and carry out.
fn sum(g: &mut Aig, a: &[Lit], b: &[Lit], mut carry: Lit) -> (Vec<Lit>, Lit) {
    let mut out = Vec::with_capacity(a.len());
    for (&x, &y) in a.iter().zip(b) {
        let p = g.xor(x, y);
        out.push(g.xor(p, carry));
        let (both, through) = (g.and(x, y), g.and(p, carry));
        carry = g.or(both, through);
    }
    (out, carry)
}

fn not(a: &[Lit]) -> Vec<Lit> {
    a.iter().map(|l| l ^ 1).collect()
}

/// a < b, unsigned.
pub fn below(g: &mut Aig, a: &[Lit], b: &[Lit]) -> Lit {
    let mut carry = TRUE;
    for (&x, &y) in a.iter().zip(b) {
        let y = y ^ 1;
        let p = g.xor(x, y);
        let (both, through) = (g.and(x, y), g.and(p, carry));
        carry = g.or(both, through);
    }
    carry ^ 1
}

pub fn below_signed(g: &mut Aig, a: &[Lit], b: &[Lit]) -> Lit {
    let (mut a, mut b) = (a.to_vec(), b.to_vec());
    *a.last_mut().unwrap() ^= 1;
    *b.last_mut().unwrap() ^= 1;
    below(g, &a, &b)
}

fn negate_if(g: &mut Aig, c: Lit, a: &[Lit]) -> Vec<Lit> {
    let flipped: Vec<Lit> = a.iter().map(|&l| g.xor(l, c)).collect();
    sum(g, &flipped, &vec![FALSE; a.len()], c).0
}

/// Quotient and remainder by long division.
fn divide(g: &mut Aig, a: &[Lit], b: &[Lit]) -> (Vec<Lit>, Vec<Lit>) {
    let w = a.len();
    let mut wide = b.to_vec();
    wide.push(FALSE);
    let (mut q, mut r) = (vec![FALSE; w], vec![FALSE; w + 1]);
    for i in (0..w).rev() {
        r.rotate_right(1);
        r[0] = a[i];
        let (less, carry) = sum(g, &r, &not(&wide), TRUE);
        q[i] = carry;
        for (x, &y) in r.iter_mut().zip(&less) {
            *x = g.mux(carry, y, *x);
        }
    }
    r.truncate(w);
    (q, r)
}

/// Shift and add along the factor with fewer unknown bits.
fn product(g: &mut Aig, x: &[Lit], y: &[Lit]) -> Vec<Lit> {
    let unknown = |v: &[Lit]| v.iter().filter(|&&l| l > TRUE).count();
    let (x, y) = if unknown(x) < unknown(y) { (y, x) } else { (x, y) };
    let w = x.len();
    let mut acc = vec![FALSE; w];
    for (i, &bit) in y.iter().enumerate() {
        if bit != FALSE {
            let row: Vec<Lit> = (0..w).map(|j| if j < i { FALSE } else { g.and(bit, x[j - i]) }).collect();
            acc = sum(g, &acc, &row, FALSE).0;
        }
    }
    acc
}

fn width_of(code: u8) -> u8 {
    match code {
        0x46..=0x4f | 0x6a..=0x78 => 32,
        _ => 64,
    }
}

fn division_trap(g: &mut Aig, code: u8, a: &Word, b: &Word) -> Option<Lit> {
    let k = match code {
        0x6d..=0x70 => code - 0x6d,
        0x7f..=0x82 => code - 0x7f,
        _ => return None,
    };
    let mut bad = nonzero(g, b) ^ 1;
    if k == 0 {
        // The one signed quotient that does not fit.
        let w = a.width();
        let (x, y) = (equals(g, &a.bits(), 1 << (w - 1)), equals(g, &b.bits(), mask(w as u8)));
        let both = g.and(x, y);
        bad = g.or(bad, both);
    }
    Some(bad)
}

fn unary(g: &mut Aig, code: u8, a: &Word) -> Word {
    let bits = a.bits();
    let w = bits.len();
    let resize = |n: usize, to: usize, sign: bool| {
        let mut b = bits[..n].to_vec();
        b.resize(to, if sign { bits[n - 1] } else { FALSE });
        Word::from_bits(b)
    };
    match code {
        0x45 | 0x50 => {
            let z = nonzero(g, a) ^ 1;
            let mut b = vec![FALSE; 32];
            b[0] = z;
            Word::from_bits(b)
        }
        0x67 | 0x79 | 0x68 | 0x7a => {
            // Count from the top (clz) or the bottom (ctz): the first set bit decides.
            let top = matches!(code, 0x67 | 0x79);
            let mut out = Known(w as u64, w as u8).bits();
            for k in (0..w).rev() {
                let bit = bits[if top { w - 1 - k } else { k }];
                for (i, o) in out.iter_mut().enumerate() {
                    *o = g.mux(bit, (k >> i & 1) as Lit, *o);
                }
            }
            Word::from_bits(out)
        }
        0x69 | 0x7b => {
            let mut out = vec![FALSE; w];
            for &bit in &bits {
                out = sum(g, &out, &vec![FALSE; w], bit).0;
            }
            Word::from_bits(out)
        }
        0xa7 => match g.sums.as_mut().map(|sums| sums.halves(&bits)) {
            // The low half of a sum is the sum of the low halves.
            Some(Some((parts, constant))) => {
                let parts: Vec<(Word, u64)> = parts.into_iter().map(|(b, f)| (Word::from_bits(b), f)).collect();
                linear(g, 32, &parts.iter().map(|(b, f)| (b, *f)).collect::<Vec<_>>(), constant, |_| bits[..32].to_vec())
            }
            _ => resize(32, 32, false),
        },
        0xac => resize(32, 64, true),
        0xad => resize(32, 64, false),
        0xc0 => resize(8, 32, true),
        0xc1 => resize(16, 32, true),
        0xc2 => resize(8, 64, true),
        0xc3 => resize(16, 64, true),
        _ => resize(32, 64, true),
    }
}

fn truth(l: Lit) -> Word {
    let mut b = vec![FALSE; 32];
    b[0] = l;
    Word::from_bits(b)
}

fn binary(g: &mut Aig, code: u8, a: &Word, b: &Word) -> Word {
    let w = width_of(code);
    let (compare, k) = match code {
        0x46..=0x4f => (true, code - 0x46),
        0x51..=0x5a => (true, code - 0x51),
        0x6a..=0x78 => (false, code - 0x6a),
        _ => (false, code - 0x7c),
    };
    if let (Known(x, _), Known(y, _)) = (a, b) {
        let (x, y) = (*x, *y);
        let (sx, sy) = (signed(x, w), signed(y, w));
        if compare {
            let t = match k {
                0 => x == y,
                1 => x != y,
                2 => sx < sy,
                3 => x < y,
                4 => sx > sy,
                5 => x > y,
                6 => sx <= sy,
                7 => x <= y,
                8 => sx >= sy,
                _ => x >= y,
            };
            return Known(t as u64, 32);
        }
        let n = (y % w as u64) as u32;
        let r = match k {
            0 => x.wrapping_add(y),
            1 => x.wrapping_sub(y),
            2 => x.wrapping_mul(y),
            3 => sx.wrapping_div(sy) as u64,
            4 => x / y,
            5 => sx.wrapping_rem(sy) as u64,
            6 => x % y,
            7 => x & y,
            8 => x | y,
            9 => x ^ y,
            10 => x << n,
            11 => (sx >> n) as u64,
            12 => x >> n,
            13 if w == 32 => (x as u32).rotate_left(n) as u64,
            13 => x.rotate_left(n),
            _ if w == 32 => (x as u32).rotate_right(n) as u64,
            _ => x.rotate_right(n),
        };
        return Known(r & mask(w), w);
    }
    let (x, y) = (a.bits(), b.bits());
    if compare {
        return truth(match k {
            0 | 1 => {
                let mut same = TRUE;
                for (&p, &q) in x.iter().zip(&y).rev() {
                    let d = g.xor(p, q);
                    same = g.and(same, d ^ 1);
                }
                same ^ k as Lit
            }
            2 => below_signed(g, &x, &y),
            3 => below(g, &x, &y),
            4 => below_signed(g, &y, &x),
            5 => below(g, &y, &x),
            6 => below_signed(g, &y, &x) ^ 1,
            7 => below(g, &y, &x) ^ 1,
            8 => below_signed(g, &x, &y) ^ 1,
            _ => below(g, &x, &y) ^ 1,
        });
    }
    let w = w as usize;
    let known = |v: &Word| if let Known(v, _) = v { Some(*v) } else { None };
    if g.sums.is_some() {
        let apart = || x.iter().zip(&y).all(|(&p, &q)| p == FALSE || q == FALSE);
        match (k, known(a), known(b)) {
            (0, ..) => return linear(g, w, &[(a, 1), (b, 1)], 0, |g| sum(g, &x, &y, FALSE).0),
            (1, ..) => return linear(g, w, &[(a, 1), (b, u64::MAX)], 0, |g| sum(g, &x, &not(&y), TRUE).0),
            (2, Some(c), _) => return linear(g, w, &[(b, c)], 0, |g| product(g, &y, &x)),
            (2, _, Some(c)) => return linear(g, w, &[(a, c)], 0, |g| product(g, &x, &y)),
            (10, _, Some(n)) => {
                let n = n as usize % w;
                return linear(g, w, &[(a, 1 << n)], 0, |_| (0..w).map(|j| if j < n { FALSE } else { x[j - n] }).collect());
            }
            // Flipping every bit is -x - 1, and words with no bit in common can as well be added.
            (9, Some(c), _) if c == mask(w as u8) => return linear(g, w, &[(b, u64::MAX)], u64::MAX, |_| not(&y)),
            (9, _, Some(c)) if c == mask(w as u8) => return linear(g, w, &[(a, u64::MAX)], u64::MAX, |_| not(&x)),
            (8 | 9, ..) if apart() => return linear(g, w, &[(a, 1), (b, 1)], 0, |g| x.iter().zip(&y).map(|(&p, &q)| g.or(p, q)).collect()),
            _ => {}
        }
    }
    Word::from_bits(match k {
        0 => sum(g, &x, &y, FALSE).0,
        1 => sum(g, &x, &not(&y), TRUE).0,
        // The order of two factors must not matter either.
        2 if g.sums.is_some() && y > x => product(g, &y, &x),
        2 => product(g, &x, &y),
        4 => divide(g, &x, &y).0,
        6 => divide(g, &x, &y).1,
        3 | 5 => {
            let (sx, sy) = (x[w - 1], y[w - 1]);
            let (p, q) = (negate_if(g, sx, &x), negate_if(g, sy, &y));
            let (quot, rem) = divide(g, &p, &q);
            if k == 3 {
                let neg = g.xor(sx, sy);
                negate_if(g, neg, &quot)
            } else {
                negate_if(g, sx, &rem)
            }
        }
        7 => x.iter().zip(&y).map(|(&p, &q)| g.and(p, q)).collect(),
        8 => x.iter().zip(&y).map(|(&p, &q)| g.or(p, q)).collect(),
        9 => x.iter().zip(&y).map(|(&p, &q)| g.xor(p, q)).collect(),
        _ => {
            // Shifts and rotations, one power of two at a time.
            let mut v = x;
            let sign = v[w - 1];
            for i in 0..w.trailing_zeros() as usize {
                let n = 1 << i;
                let moved: Vec<Lit> = (0..w)
                    .map(|j| match k {
                        10 => if j >= n { v[j - n] } else { FALSE },
                        11 => if j + n < w { v[j + n] } else { sign },
                        12 => if j + n < w { v[j + n] } else { FALSE },
                        13 => v[(j + w - n) % w],
                        _ => v[(j + n) % w],
                    })
                    .collect();
                v = v.iter().zip(&moved).map(|(&p, &q)| g.mux(y[i], q, p)).collect();
            }
            v
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Every integer instruction, on wires, against the same instruction on numbers.
    #[test]
    fn wires_compute_what_numbers_do() {
        let mut seed = 0x0123_4567_89ab_cdefu64;
        let mut rnd = move || {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            seed
        };
        let edge = [0u64, 1, 2, 3, 7, 31, 32, 33, 63, 64, 127, 128, 255, 0x7fff_ffff, 0x8000_0000, 0xffff_ffff, 1 << 63, u64::MAX];
        let twos: Vec<u8> = (0x46..=0x4f).chain(0x51..=0x5a).chain(0x6a..=0x78).chain(0x7c..=0x8a).collect();
        for code in twos {
            let w = width_of(code);
            for round in 0..60 {
                let mut take = |r: usize| if r % 3 == 0 { edge[(rnd() >> 9) as usize % edge.len()] } else { rnd() >> (rnd() % 60) } & mask(w);
                let (x, y) = (take(round), take(round + 1));
                let mut g = Aig::new(1 << 22, 0);
                let wire = |v: u64, g: &mut Aig| Wires((0..w).map(|_| g.input(&[])).collect::<Vec<_>>().into()).tap(v);
                let (a, va) = wire(x, &mut g);
                let (b, vb) = wire(y, &mut g);
                let inputs = [va, vb];
                let read = |g: &Aig, word: &Word| {
                    let v = g.eval(|i| inputs[i / w as usize] >> (i % w as usize) & 1 == 1);
                    word.bits().iter().enumerate().fold(0u64, |t, (i, &l)| t | ((v[(l >> 1) as usize] ^ (l & 1 == 1)) as u64) << i)
                };
                if let Some(bad) = division_trap(&mut g, code, &a, &b) {
                    let real = y == 0 || (matches!(code, 0x6d | 0x7f) && x == 1 << (w - 1) && y == mask(w));
                    assert_eq!(read(&g, &truth(bad)) == 1, real, "{code:#x} {x:#x} {y:#x}");
                    if real {
                        continue;
                    }
                }
                let mixed = [(a.clone(), b.clone()), (Known(x, w), b.clone()), (a.clone(), Known(y, w))];
                let Known(want, ww) = binary(&mut g, code, &Known(x, w), &Known(y, w)) else { unreachable!() };
                for (p, q) in mixed {
                    let got = binary(&mut g, code, &p, &q);
                    assert_eq!((read(&g, &got), got.width()), (want, ww as usize), "{code:#x} {x:#x} {y:#x}");
                }
            }
        }
        for (code, w) in [(0x45, 32), (0x50, 64), (0x67, 32), (0x68, 32), (0x69, 32), (0x79, 64), (0x7a, 64), (0x7b, 64), (0xa7, 64), (0xac, 32),
            (0xad, 32), (0xc0, 32), (0xc1, 32), (0xc2, 64), (0xc3, 64), (0xc4, 64)] {
            for round in 0..60 {
                let x = if round % 3 == 0 { edge[(rnd() >> 9) as usize % edge.len()] } else { rnd() >> (rnd() % 60) } & mask(w);
                let s = signed(x, w);
                let want = match code {
                    0x45 | 0x50 => (x == 0) as u64,
                    0x67 => (x as u32).leading_zeros() as u64,
                    0x79 => x.leading_zeros() as u64,
                    0x68 => (x as u32).trailing_zeros() as u64,
                    0x7a => x.trailing_zeros() as u64,
                    0x69 | 0x7b => x.count_ones() as u64,
                    0xa7 | 0xad => x as u32 as u64,
                    0xac | 0xc4 => s as i32 as i64 as u64,
                    0xc0 => s as i8 as i32 as u32 as u64,
                    0xc1 => s as i16 as i32 as u32 as u64,
                    0xc2 => s as i8 as i64 as u64,
                    _ => s as i16 as i64 as u64,
                };
                let mut g = Aig::new(1 << 20, 0);
                let a = Wires((0..w).map(|_| g.input(&[])).collect::<Vec<_>>().into());
                let got = unary(&mut g, code, &a);
                let v = g.eval(|i| x >> i & 1 == 1);
                let got = got.bits().iter().enumerate().fold(0u64, |t, (i, &l)| t | ((v[(l >> 1) as usize] ^ (l & 1 == 1)) as u64) << i);
                assert_eq!(got, want, "{code:#x} {x:#x}");
                assert_eq!(unary(&mut g, code, &Known(x, w)).bits().iter().enumerate().fold(0u64, |t, (i, &l)| t | (l as u64) << i), want);
            }
        }
    }

    /// Long random calculations in a circuit that recognises sums, against the same calculation on numbers.
    #[test]
    fn recognised_sums_are_equal() {
        let mut seed = 0x9e37_79b9_7f4a_7c15u64;
        let mut rnd = move |n: u64| {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            (seed >> 11) % n
        };
        let mut reused = 0;
        for _ in 0..400 {
            let mut g = Aig::with_sums(1 << 22, 0);
            let inputs: Vec<u64> = (0..4).map(|_| rnd(u64::MAX) >> rnd(64)).collect();
            // Two words of 32 wires and two of 64, each with its value.
            let mut pool: Vec<(Word, u64)> = vec![];
            for (i, w) in [(0, 32u8), (1, 32), (2, 64), (3, 64)] {
                pool.push((Wires((0..w).map(|_| g.input(&[])).collect::<Vec<_>>().into()), inputs[i] & mask(w)));
            }
            let wires: Vec<bool> = [(0, 32), (1, 32), (2, 64), (3, 64)].iter().flat_map(|&(i, w)| (0..w).map(move |b| (i, b))).map(|(i, b): (usize, u32)| inputs[i] >> b & 1 == 1).collect();
            for _ in 0..40 {
                let (a, x) = pool[rnd(pool.len() as u64) as usize].clone();
                let w = a.width() as u8;
                let same: Vec<_> = pool.iter().filter(|p| p.0.width() == w as usize).cloned().collect();
                let (b, y) = match rnd(3) {
                    0 => {
                        let v = [1, 2, 3, 8, 31, 0xffff_ffff, u64::MAX, rnd(u64::MAX)][rnd(8) as usize] & mask(w);
                        (Known(v, w), v)
                    }
                    _ => same[rnd(same.len() as u64) as usize].clone(),
                };
                if rnd(12) == 0 {
                    let code = if w == 64 { 0xa7 } else { [0xac, 0xad][rnd(2) as usize] };
                    let Known(v, _) = unary(&mut g, code, &Known(x, w)) else { unreachable!() };
                    pool.push((unary(&mut g, code, &a), v));
                    continue;
                }
                // add and subtract most, then multiply, and, or, xor, shift left, shift right, rotate
                let k = [0, 0, 0, 1, 1, 2, 7, 8, 9, 9, 10, 10, 12, 13][rnd(14) as usize] + if w == 32 { 0x6a } else { 0x7c };
                let Known(v, _) = binary(&mut g, k, &Known(x, w), &Known(y, w)) else { unreachable!() };
                let before = g.len();
                let (one, other) = (binary(&mut g, k, &a, &b), if matches!((k - 0x6a) % 0x12, 0 | 2) { binary(&mut g, k, &b, &a) } else { binary(&mut g, k, &a, &b) });
                assert_eq!(one.bits(), other.bits(), "the order of two operands matters in {k:#x}");
                reused += (g.len() == before) as u32;
                pool.push((one, v));
            }
            let v = g.eval(|i| wires[i]);
            for (word, want) in &pool {
                let got = word.bits().iter().enumerate().fold(0u64, |t, (i, &l)| t | ((v[(l >> 1) as usize] ^ (l & 1 == 1)) as u64) << i);
                assert_eq!(got, *want);
            }
        }
        assert!(reused > 1000);
    }

    /// Five numbers in any order and grouping, by hand or through a product, are one word.
    #[test]
    fn the_order_of_a_sum_does_not_matter() {
        let mut g = Aig::with_sums(1 << 20, 0);
        let v: Vec<Word> = (0..5).map(|_| Wires((0..32).map(|_| g.input(&[])).collect::<Vec<_>>().into())).collect();
        let mut add = |a: &Word, b: &Word| binary(&mut g, 0x6a, a, b);
        let ab = add(&v[0], &v[1]);
        let abc = add(&ab, &v[2]);
        let abcd = add(&abc, &v[3]);
        let one = add(&abcd, &v[4]);
        let ed = add(&v[4], &v[3]);
        let ca = add(&v[2], &v[0]);
        let edb = add(&ed, &v[1]);
        let other = add(&edb, &ca);
        assert_eq!(one.bits(), other.bits());
        let size = g.len();
        // (a + b) * 7 + b  is  a * 8 - a + (b << 3)
        let left = binary(&mut g, 0x6c, &ab, &Known(7, 32));
        let left = binary(&mut g, 0x6a, &left, &v[1]);
        let a8 = binary(&mut g, 0x74, &v[0], &Known(3, 32));
        let a7 = binary(&mut g, 0x6b, &a8, &v[0]);
        let b8 = binary(&mut g, 0x74, &v[1], &Known(3, 32));
        let right = binary(&mut g, 0x6a, &b8, &a7);
        assert_eq!(left.bits(), right.bits());
        assert!(g.len() > size);
    }

    trait Tap: Sized {
        fn tap(self, v: u64) -> (Self, u64) {
            (self, v)
        }
    }
    impl Tap for Word {}
}
