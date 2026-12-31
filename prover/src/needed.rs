//! What is left of a translation when everything is switched off that its tests don't need.
//!
//! Useless code can hide that two translations are the same work, whether it runs or not. So quench/alike.py compares only operations
//! that matter: each is switched off, first together with its neighbours and then alone, and stays off if every test still ends the
//! same. Steps are counted and no clock is read, so validators agree.
//!
//! A detour is code that the tests do need and that does nothing: a value is stored and read back, or changed and changed back. So all
//! values are watched while the tests run. An operation that always gives what another one was given last only passes it on, and one that
//! always gives the same is a number.
//!
//! What is left is told in two ways. One is the operations in order. The other is what each of them was computed from, some steps back:
//! a compiler, or a copy in disguise, can shuffle the order, but not that.

use crate::prove::Input;
use crate::wasm::{unary, Module, Op, Res};
use std::collections::{BTreeSet, HashMap};

/// Longer tests are left out.
const LONGEST: u64 = 2_000_000;
/// Judge by the tests that reach nearly everything soonest, and by more of them up to this many, or this many steps of the C in all.
const TESTS: usize = 40;
const SUITE: u64 = 40_000;
/// For the whole module. One that is still not read by then is refused, so that nobody can hide by being slow.
const BUDGET: u64 = 8_000_000_000;
const DEPTH: u32 = 10_000;
const PAGE: usize = 1024;

/// What an operation does instead when it is switched off. A branch is not taken, or it is; a call gives its first or last argument, or
/// nothing; anything without a result does nothing.
const ON: u8 = 0;
const FIRST: u8 = 1; // gives its first operand
const SECOND: u8 = 2;
const ZERO: u8 = 3;
/// These two change nothing that a test sees. The operation gives what `echo` names, or the number that it gave every time.
const PASS: u8 = 4;
const SAME: u8 = 5;
/// An operation with fewer different values than this may agree with another by chance.
const VALUES: usize = 4;
/// How many steps back an operation is told apart by what it was computed from.
const BACK: usize = 3;

struct Trap;

/// An instruction, in line with those inside its blocks.
struct Step<'a> {
    op: Option<&'a Op>, // None closes a block
    func: usize,
    again: usize, // where a branch to this block goes
    after: usize, // where a block ends
    other: usize, // where the else part starts
}

struct Label {
    again: usize,
    after: usize,
    height: usize,
    keep: usize,
}

/// A value, and the step that made it plus one. 0 if no step did, as for the input.
type V = (u64, u32);

struct Machine<'a> {
    made: Vec<[u32; 2]>, // who made what each step was given last
    cells: HashMap<usize, u32>, // who made what is stored at each place, while watching or tracing
    through: bool,    // while tracing: memory only passes values on
    idle: Vec<u8>,    // and so does a step that always gives its first or second operand
    fresh: Vec<bool>, // loads that read what no step stored, and stores to the output
    trace: Option<BTreeSet<(u32, u32)>>, // (user, maker): what each step computes with, while tracing
    m: &'a Module,
    steps: Vec<Step<'a>>,
    start: Vec<usize>,
    buffers: (usize, usize),
    memory: Vec<u8>,
    dirty: Vec<bool>,
    touched: Vec<usize>,
    globals: Vec<u64>,
    off: Vec<u8>,
    ran: Vec<bool>,  // what the current run has reached
    known: Vec<bool>, // what may be reached. Anything else counts as a trap
    left: u64,
    given: Vec<[u64; 2]>, // the first and last operand that each step had last. For a store, the place and the value
    asked: Vec<usize>,    // the steps that `echo` names, whose operands are kept
    keep: Vec<bool>,
    echo: Vec<(usize, usize)>, // for PASS: which operand of which step
    number: Vec<u64>,          // for SAME
    seen: Vec<Seen>,           // while watching
}

/// What a step gave while it was watched.
#[derive(Clone, Default)]
struct Seen {
    differs: [bool; 2], // from its first and from its second operand, at least once
    values: Vec<u64>, // different ones, up to VALUES
    /// The operands that agreed every time, and the stores that wrote this place last.
    like: Option<(Vec<(usize, usize)>, Vec<usize>)>,
    /// Those of them that this value was made from, every time.
    back: Option<Vec<(usize, usize)>>,
}

/// What a load makes of eight bytes.
fn read(op: &Op, raw: u64) -> u64 {
    let Op::Load { bytes, width, signed, .. } = op else { return raw };
    let shift = 64 - 8 * bytes;
    let v = if *signed { ((raw << shift) as i64 >> shift) as u64 } else { raw << shift >> shift };
    if *width == 32 { v as u32 as u64 } else { v }
}

type End = Option<(i32, Vec<u8>)>;

struct Test {
    index: usize,
    steps: u64,
    end: End,
    reach: Vec<bool>,
    in_c: Vec<bool>, // what it reaches in the C, and how long that takes
    cost: u64,
}

fn lay<'a>(ops: &'a [Op], func: usize, out: &mut Vec<Step<'a>>) {
    let step = |op| Step { op, func, again: 0, after: 0, other: 0 };
    for op in ops {
        let at = out.len();
        out.push(step(Some(op)));
        match op {
            Op::Block { body, .. } | Op::Loop { body, .. } => lay(body, func, out),
            Op::If { then, other, .. } => {
                lay(then, func, out);
                out.push(step(None));
                out[at].other = out.len();
                lay(other, func, out);
            }
            _ => continue,
        }
        out.push(step(None));
        out[at].after = out.len();
        out[at].again = if matches!(op, Op::Loop { .. }) { at + 1 } else { out.len() };
    }
}

impl<'a> Machine<'a> {
    fn new(m: &'a Module) -> Res<Self> {
        let (mut steps, mut start) = (vec![], vec![]);
        for (func, (_, body)) in m.code.iter().enumerate() {
            start.push(steps.len());
            lay(body, func, &mut steps);
            steps.push(Step { op: Some(&Op::Return), func, again: 0, after: 0, other: 0 });
        }
        let n = steps.len();
        let mut v = Machine {
            through: false, idle: vec![0; n], fresh: vec![false; n], made: vec![[0; 2]; n], cells: Default::default(), trace: None,
            m, steps, start, buffers: (0, 0), memory: m.memory.clone(), dirty: vec![false; m.memory.len() / PAGE + 1], touched: vec![],
            globals: m.globals.iter().map(|g| g.0).collect(), off: vec![ON; n], ran: vec![false; n], known: vec![true; n], left: 0,
            given: vec![[0; 2]; n], asked: vec![], keep: vec![false; n], echo: vec![(0, 0); n], number: vec![0; n], seen: vec![],
        };
        let mut address = |name| v.export(name, &[], 1000).map(|a| a as u32 as usize).ok_or("no buffers");
        v.buffers = (address("in_ptr")?, address("out_ptr")?);
        Ok(v)
    }

    fn export(&mut self, name: &str, args: &[u64], steps: u64) -> Option<u64> {
        let mut stack: Vec<V> = args.iter().map(|&a| (a, 0)).collect();
        self.left = steps;
        let f = *self.m.exports.get(name)? as usize;
        if self.seen.is_empty() { self.call::<false>(f, &mut stack, 0) } else { self.call::<true>(f, &mut stack, 0) }.ok()?;
        stack.pop().map(|v| v.0)
    }

    /// What a test shows, None for a trap, and the steps it took. Every run starts from fresh memory.
    fn run(&mut self, t: &Input, most: u64) -> (End, u64) {
        self.ran.fill(false);
        self.cells.clear();
        for p in self.touched.drain(..) {
            let part = p * PAGE..((p + 1) * PAGE).min(self.memory.len());
            self.memory[part.clone()].copy_from_slice(&self.m.memory[part]);
            self.dirty[p] = false;
        }
        for (g, first) in self.globals.iter_mut().zip(&self.m.globals) {
            *g = first.0;
        }
        if self.seen.is_empty() {
            self.asked.iter().for_each(|&i| self.given[i] = [0; 2]);
        } else {
            self.keep.fill(false); // while watching: what this run has reached with its operands
        }
        let (from, to) = self.buffers;
        let end = match self.write(from, &t.bytes) {
            Ok(()) => self.export("run_case", &[t.bytes.len() as u64, t.cap as u64], most),
            Err(Trap) => None,
        };
        let shown = end.map(|rc| {
            let rc = rc as u32 as i32;
            let to = to.min(self.memory.len());
            (rc, self.memory[to..(to + (rc.max(0) as usize).min(t.cap as usize)).min(self.memory.len())].to_vec())
        });
        (shown, most - self.left)
    }

    fn room(&mut self, at: usize, n: usize, change: bool) -> Result<std::ops::Range<usize>, Trap> {
        if at + n > self.memory.len() {
            return Err(Trap);
        }
        if change && n > 0 {
            for p in at / PAGE..=(at + n - 1) / PAGE {
                if !self.dirty[p] {
                    self.dirty[p] = true;
                    self.touched.push(p);
                }
            }
        }
        Ok(at..at + n)
    }

    fn write(&mut self, at: usize, bytes: &[u8]) -> Result<(), Trap> {
        let place = self.room(at, bytes.len(), true)?;
        self.memory[place].copy_from_slice(bytes);
        Ok(())
    }

    /// The step at `pc` gave `v`. A load says from where.
    fn watch(&mut self, pc: usize, v: u64, place: Option<usize>) {
        let (given, keep, steps, op) = (&self.given, &self.keep, &self.steps, self.steps[pc].op.unwrap());
        let s = &mut self.seen[pc];
        for k in 0..2 {
            s.differs[k] |= place.is_some() || given[pc][k] != v;
        }
        if s.values.len() < VALUES && !s.values.contains(&v) {
            s.values.push(v);
        }
        // What it was made from, some steps back.
        let (mut from, mut at) = (vec![pc], 0);
        while at < from.len() && from.len() < 48 {
            for m in self.made[from[at]] {
                if m > 0 && !from.contains(&(m as usize - 1)) {
                    from.push(m as usize - 1);
                }
            }
            at += 1;
        }
        let holds = |&(i, k): &(usize, usize)| keep[i] && given[i][k] == v;
        match &mut s.back {
            Some(back) => back.retain(|x| from.contains(&x.0) && holds(x)),
            None => s.back = Some(from[1..].iter().flat_map(|&i| [(i, 0), (i, 1)]).filter(|x| holds(x)).collect()),
        }
        let wrote = |i: usize| place.is_some_and(|p| given[i][0] == p as u64 && read(op, given[i][1]) == v);
        match &mut s.like {
            Some((like, stores)) => {
                like.retain(|&(i, k)| keep[i] && given[i][k] == v);
                stores.retain(|&i| keep[i] && wrote(i));
            }
            None => {
                let there = || (0..steps.len()).filter(|&i| keep[i] && i != pc);
                let like = there().flat_map(|i| [(i, 0), (i, 1)]).filter(|&(i, k)| given[i][k] == v).collect();
                let stores = there().filter(|&i| matches!(steps[i].op, Some(Op::Store { .. })) && wrote(i)).collect();
                s.like = Some((like, stores));
            }
        }
    }

    fn call<const WATCH: bool>(&mut self, func: usize, stack: &mut Vec<V>, depth: u32) -> Result<(), Trap> {
        let m = self.m;
        let (params, results) = &m.types[m.funcs[func] as usize];
        if depth > DEPTH {
            return Err(Trap);
        }
        let mut locals = stack.split_off(stack.len() - params.len());
        locals.resize(params.len() + m.code[func].0.len(), (0, 0));
        let base = stack.len();
        let mut labels: Vec<Label> = vec![];
        let mut pc = self.start[func];
        macro_rules! pop {
            () => {
                stack.pop().ok_or(Trap)?
            };
        }
        // While tracing: this step used what those made.
        macro_rules! uses {
            ($($maker:expr),*) => {
                if let Some(t) = &mut self.trace {
                    $( t.insert((pc as u32 + 1, $maker)); )*
                }
            };
        }
        // Keep the top `$n` values, and nothing else above `$height`.
        macro_rules! keep {
            ($n:expr, $height:expr) => {{
                let from = stack.len() - $n;
                stack.drain($height..from);
            }};
        }
        macro_rules! branch {
            ($n:expr) => {{
                let n = $n as usize;
                if n >= labels.len() {
                    keep!(results.len(), base);
                    return Ok(());
                }
                labels.truncate(labels.len() - n);
                let l = labels.last().unwrap();
                keep!(l.keep, l.height);
                pc = l.again;
                if l.again == l.after {
                    labels.pop();
                }
                continue;
            }};
        }
        // Remember what this step was given.
        macro_rules! given {
            ($a:expr, $b:expr) => {
                if WATCH || self.keep[pc] {
                    self.given[pc] = [$a.0, $b.0];
                    self.made[pc] = [$a.1, $b.1];
                    if WATCH {
                        self.keep[pc] = true;
                    }
                }
            };
        }
        // What this step gives: what it should, one of its operands if it is off, or what it is known to give.
        macro_rules! give {
            ($on:expr, $first:expr, $second:expr, $moves:expr) => {{
                let me = pc as u32 + 1;
                let v: V = match self.off[pc] {
                    ON if self.through && self.idle[pc] > 0 => ($on, if self.idle[pc] == 1 { $first.1 } else { $second.1 }),
                    ON => {
                        uses!($first.1, $second.1);
                        ($on, if $moves { $first.1 } else { me })
                    }
                    FIRST => $first,
                    SECOND => $second,
                    PASS => {
                        let (i, k) = self.echo[pc];
                        (read(self.steps[pc].op.unwrap(), self.given[i][k]), self.made[i][k])
                    }
                    SAME => (self.number[pc], me),
                    _ => (0, 0),
                };
                stack.push(v);
                v.0
            }};
        }
        macro_rules! skip_call {
            ($type:expr, $off:expr) => {{
                let (p, r) = &m.types[$type as usize];
                let given = stack.split_off(stack.len() - p.len());
                let v = if $off == FIRST { given.first() } else if $off == SECOND { given.last() } else { None };
                stack.extend(std::iter::repeat_n(v.copied().unwrap_or((0, 0)), r.len()));
            }};
        }
        loop {
            self.left = self.left.checked_sub(1).ok_or(Trap)?;
            if !self.known[pc] {
                return Err(Trap);
            }
            self.ran[pc] = true;
            let off = self.off[pc];
            let Some(op) = self.steps[pc].op else {
                pc = labels.pop().ok_or(Trap)?.after;
                continue;
            };
            match op {
                Op::Block { arity_in, arity_out, .. } | Op::Loop { arity_in, arity_out, .. } | Op::If { arity_in, arity_out, .. } => {
                    let s = &self.steps[pc];
                    let mut next = pc + 1;
                    if let Op::If { .. } = op {
                        let c = pop!();
                        if off == ON {
                            uses!(c.1);
                        }
                        let c = c.0 as u32 != 0;
                        if !(off == SECOND || off == ON && c) {
                            next = s.other;
                        }
                    }
                    let keep = if let Op::Loop { .. } = op { arity_in } else { arity_out };
                    labels.push(Label { again: s.again, after: s.after, height: stack.len() - *arity_in as usize, keep: *keep as usize });
                    pc = next;
                    continue;
                }
                Op::Br(n) => branch!(*n),
                Op::BrIf(n) => {
                    let c = pop!();
                    if off == ON {
                        uses!(c.1);
                    }
                    let c = c.0 as u32 != 0;
                    if off == SECOND || off == ON && c {
                        branch!(*n)
                    }
                }
                Op::BrTable(to) => {
                    let k = pop!();
                    if off == ON {
                        uses!(k.1);
                    }
                    let k = k.0 as u32 as usize;
                    branch!(to[if off == ON { k.min(to.len() - 1) } else { to.len() - 1 }])
                }
                Op::Return => branch!(labels.len()),
                Op::Unreachable => return Err(Trap),
                Op::Call(f) => {
                    if off == ON {
                        self.call::<WATCH>(*f as usize, stack, depth + 1)?
                    } else {
                        skip_call!(m.funcs[*f as usize], off)
                    }
                }
                Op::CallIndirect(t) => {
                    let k = pop!().0 as u32;
                    if off == ON {
                        let f = *m.table.get(&k).ok_or(Trap)? as usize;
                        if m.types[m.funcs[f] as usize] != m.types[*t as usize] {
                            return Err(Trap);
                        }
                        self.call::<WATCH>(f, stack, depth + 1)?
                    } else {
                        skip_call!(*t, off)
                    }
                }
                Op::Drop => {
                    pop!();
                }
                Op::Select => {
                    let (c, b, a) = (pop!(), pop!(), pop!());
                    given!(a, b);
                    if off == ON {
                        uses!(c.1);
                    }
                    let c = c.0 as u32 != 0;
                    let v = give!(if c { a.0 } else { b.0 }, a, b, false);
                    if WATCH {
                        self.watch(pc, v, None);
                    }
                }
                Op::LocalGet(k) => stack.push(locals[*k as usize]),
                Op::LocalSet(k) => locals[*k as usize] = pop!(),
                Op::LocalTee(k) => locals[*k as usize] = *stack.last().ok_or(Trap)?,
                Op::GlobalGet(k) => stack.push(if off == ON { (self.globals[*k as usize], pc as u32 + 1) } else { (0, 0) }),
                Op::GlobalSet(k) => {
                    let v = pop!();
                    if off == ON {
                        uses!(v.1);
                        self.globals[*k as usize] = v.0;
                    }
                }
                Op::Load { bytes, offset, .. } => {
                    let place = pop!();
                    let at = place.0 as u32 as usize + *offset as usize;
                    let inside = if WATCH || self.trace.is_some() { self.cells.get(&at).copied().unwrap_or(0) } else { 0 };
                    given!((at as u64, place.1), (at as u64, inside));
                    if self.through && inside > 0 && off == ON {
                        let place = self.room(at, *bytes as usize, false)?;
                        let mut b = [0; 8];
                        b[..*bytes as usize].copy_from_slice(&self.memory[place]);
                        stack.push((read(op, u64::from_le_bytes(b)), inside));
                        pc += 1;
                        continue;
                    }
                    self.fresh[pc] |= self.through;
                    let v = give!(
                        {
                            let place = self.room(at, *bytes as usize, false)?;
                            let mut b = [0; 8];
                            b[..*bytes as usize].copy_from_slice(&self.memory[place]);
                            read(op, u64::from_le_bytes(b))
                        },
                        (0, place.1),
                        (0, inside),
                        false
                    );
                    if WATCH {
                        self.watch(pc, v, Some(at));
                    }
                }
                Op::Store { bytes, offset } => {
                    let v = pop!();
                    let place = pop!();
                    let at = place.0 as u32 as usize + *offset as usize;
                    given!((at as u64, place.1), v);
                    if off == ON {
                        uses!(place.1, v.1);
                        if WATCH || self.trace.is_some() {
                            self.cells.insert(at, v.1);
                        }
                        self.fresh[pc] |= self.through && at >= self.buffers.1 && at < self.buffers.1 + 65536;
                        self.write(at, &v.0.to_le_bytes()[..*bytes as usize])?;
                    }
                }
                Op::MemorySize => stack.push(((self.memory.len() / 65536) as u64, 0)),
                Op::MemoryCopy => {
                    let (n, from, to) = (pop!(), pop!(), pop!());
                    if off == ON {
                        uses!(n.1, from.1, to.1);
                    }
                    let (n, from, to) = (n.0 as u32 as usize, from.0 as u32 as usize, to.0 as u32 as usize);
                    if off == ON {
                        if self.trace.is_some() {
                            for k in 0..n {
                                match self.cells.get(&(from + k)).copied() { Some(v) => self.cells.insert(to + k, v), None => self.cells.remove(&(to + k)) };
                            }
                        }
                        let (from, to) = (self.room(from, n, false)?, self.room(to, n, true)?);
                        self.memory.copy_within(from, to.start);
                        self.left = self.left.saturating_sub(n as u64 / 8);
                    }
                }
                Op::MemoryFill => {
                    let (n, v, to) = (pop!(), pop!(), pop!());
                    if off == ON {
                        uses!(n.1, v.1, to.1);
                        if self.trace.is_some() {
                            for k in 0..n.0 as u32 as usize {
                                self.cells.insert(to.0 as u32 as usize + k, v.1);
                            }
                        }
                    }
                    let (n, v, to) = (n.0 as u32 as usize, v.0, to.0 as u32 as usize);
                    if off == ON {
                        let to = self.room(to, n, true)?;
                        self.memory[to].fill(v as u8);
                        self.left = self.left.saturating_sub(n as u64 / 8);
                    }
                }
                Op::Const(v, _) => stack.push(if off == ON { (*v, pc as u32 + 1) } else { (0, 0) }),
                Op::Num(code) if unary(*code) => {
                    let a = pop!();
                    given!(a, a);
                    let same = if *code == 0xa7 { (a.0 as u32 as u64, a.1) } else { a };
                    // A change of width only passes the value on.
                    let v = give!(number(*code, a.0, 0)?, same, same, matches!(*code, 0xa7 | 0xac | 0xad | 0xbc..=0xbf | 0xc0..=0xc4));
                    if WATCH {
                        self.watch(pc, v, None);
                    }
                }
                Op::Num(code) => {
                    let (b, a) = (pop!(), pop!());
                    given!(a, b);
                    let v = give!(number(*code, a.0, b.0)?, a, b, false);
                    if WATCH {
                        self.watch(pc, v, None);
                    }
                }
            }
            pc += 1;
        }
    }
}

fn number(op: u8, a: u64, b: u64) -> Result<u64, Trap> {
    let (x, y) = (a as u32, b as u32);
    let (i, j) = (x as i32, y as i32);
    let (p, q) = (a as i64, b as i64);
    Ok(match op {
        0x45 => (x == 0) as u64,
        0x46 => (x == y) as u64,
        0x47 => (x != y) as u64,
        0x48 => (i < j) as u64,
        0x49 => (x < y) as u64,
        0x4a => (i > j) as u64,
        0x4b => (x > y) as u64,
        0x4c => (i <= j) as u64,
        0x4d => (x <= y) as u64,
        0x4e => (i >= j) as u64,
        0x4f => (x >= y) as u64,
        0x50 => (a == 0) as u64,
        0x51 => (a == b) as u64,
        0x52 => (a != b) as u64,
        0x53 => (p < q) as u64,
        0x54 => (a < b) as u64,
        0x55 => (p > q) as u64,
        0x56 => (a > b) as u64,
        0x57 => (p <= q) as u64,
        0x58 => (a <= b) as u64,
        0x59 => (p >= q) as u64,
        0x5a => (a >= b) as u64,
        0x67 => x.leading_zeros() as u64,
        0x68 => x.trailing_zeros() as u64,
        0x69 => x.count_ones() as u64,
        0x6a => x.wrapping_add(y) as u64,
        0x6b => x.wrapping_sub(y) as u64,
        0x6c => x.wrapping_mul(y) as u64,
        0x6d => i.checked_div(j).ok_or(Trap)? as u32 as u64,
        0x6e => x.checked_div(y).ok_or(Trap)? as u64,
        0x6f => if j == 0 { return Err(Trap) } else { i.wrapping_rem(j) as u32 as u64 },
        0x70 => x.checked_rem(y).ok_or(Trap)? as u64,
        0x71 => (x & y) as u64,
        0x72 => (x | y) as u64,
        0x73 => (x ^ y) as u64,
        0x74 => x.wrapping_shl(y) as u64,
        0x75 => i.wrapping_shr(y) as u32 as u64,
        0x76 => x.wrapping_shr(y) as u64,
        0x77 => x.rotate_left(y & 31) as u64,
        0x78 => x.rotate_right(y & 31) as u64,
        0x79 => a.leading_zeros() as u64,
        0x7a => a.trailing_zeros() as u64,
        0x7b => a.count_ones() as u64,
        0x7c => a.wrapping_add(b),
        0x7d => a.wrapping_sub(b),
        0x7e => a.wrapping_mul(b),
        0x7f => p.checked_div(q).ok_or(Trap)? as u64,
        0x80 => a.checked_div(b).ok_or(Trap)?,
        0x81 => if q == 0 { return Err(Trap) } else { p.wrapping_rem(q) as u64 },
        0x82 => a.checked_rem(b).ok_or(Trap)?,
        0x83 => a & b,
        0x84 => a | b,
        0x85 => a ^ b,
        0x86 => a.wrapping_shl(y),
        0x87 => p.wrapping_shr(y) as u64,
        0x88 => a.wrapping_shr(y),
        0x89 => a.rotate_left(y & 63),
        0x8a => a.rotate_right(y & 63),
        0xa7 | 0xad => x as u64,
        0xac => i as u64,
        0xc0 => x as i8 as u32 as u64,
        0xc1 => x as i16 as u32 as u64,
        0xc2 => a as i8 as u64,
        0xc3 => a as i16 as u64,
        0xc4 => i as u64,
        _ => float(op, a, b)?,
    })
}

/// Floating point, where a result that is not a number is always the same one, as in the sandbox.
fn float(op: u8, a: u64, b: u64) -> Result<u64, Trap> {
    let (x, y, p, q) = (f32::from_bits(a as u32), f32::from_bits(b as u32), f64::from_bits(a), f64::from_bits(b));
    let single = |v: f32| if v.is_nan() { 0x7fc0_0000 } else { v.to_bits() as u64 };
    let double = |v: f64| if v.is_nan() { 0x7ff8_0000_0000_0000 } else { v.to_bits() };
    // Of two zeros, the one with a sign is smaller.
    let least = |a: f64, b: f64| if a.is_nan() || b.is_nan() { f64::NAN } else if a < b || a == b && a.is_sign_negative() { a } else { b };
    // A float to an integer traps unless its whole part fits.
    let whole = |v: f64, low: f64, bits: i32| {
        let v = v.trunc();
        if v >= low && v < 2f64.powi(bits) { Ok(v) } else { Err(Trap) }
    };
    Ok(match op {
        0x5b => (x == y) as u64,
        0x5c => (x != y) as u64,
        0x5d => (x < y) as u64,
        0x5e => (x > y) as u64,
        0x5f => (x <= y) as u64,
        0x60 => (x >= y) as u64,
        0x61 => (p == q) as u64,
        0x62 => (p != q) as u64,
        0x63 => (p < q) as u64,
        0x64 => (p > q) as u64,
        0x65 => (p <= q) as u64,
        0x66 => (p >= q) as u64,
        0x8b => a & 0x7fff_ffff,
        0x8c => (a ^ 0x8000_0000) & 0xffff_ffff,
        0x8d => single(x.ceil()),
        0x8e => single(x.floor()),
        0x8f => single(x.trunc()),
        0x90 => single(x.round_ties_even()),
        0x91 => single(x.sqrt()),
        0x92 => single(x + y),
        0x93 => single(x - y),
        0x94 => single(x * y),
        0x95 => single(x / y),
        0x96 => single(least(x as f64, y as f64) as f32),
        0x97 => single(-least(-x as f64, -y as f64) as f32),
        0x98 => a & 0x7fff_ffff | b & 0x8000_0000,
        0x99 => a & !(1 << 63),
        0x9a => a ^ 1 << 63,
        0x9b => double(p.ceil()),
        0x9c => double(p.floor()),
        0x9d => double(p.trunc()),
        0x9e => double(p.round_ties_even()),
        0x9f => double(p.sqrt()),
        0xa0 => double(p + q),
        0xa1 => double(p - q),
        0xa2 => double(p * q),
        0xa3 => double(p / q),
        0xa4 => double(least(p, q)),
        0xa5 => double(-least(-p, -q)),
        0xa6 => a & !(1 << 63) | b & 1 << 63,
        0xa8 => whole(x as f64, -2f64.powi(31), 31)? as i32 as u32 as u64,
        0xa9 => whole(x as f64, 0.0, 32)? as u64,
        0xaa => whole(p, -2f64.powi(31), 31)? as i32 as u32 as u64,
        0xab => whole(p, 0.0, 32)? as u64,
        0xae => whole(x as f64, -2f64.powi(63), 63)? as i64 as u64,
        0xaf => whole(x as f64, 0.0, 64)? as u64,
        0xb0 => whole(p, -2f64.powi(63), 63)? as i64 as u64,
        0xb1 => whole(p, 0.0, 64)? as u64,
        0xb2 => single(a as u32 as i32 as f32),
        0xb3 => single(a as u32 as f32),
        0xb4 => single(a as i64 as f32),
        0xb5 => single(a as f32),
        0xb6 => single(p as f32),
        0xb7 => double(a as u32 as i32 as f64),
        0xb8 => double(a as u32 as f64),
        0xb9 => double(a as i64 as f64),
        0xba => double(a as f64),
        0xbb => double(x as f64),
        0xbc..=0xbf => a,
        // These stop at the largest and smallest integer instead of trapping, as `as` does.
        0xe0 => x as i32 as u32 as u64,
        0xe1 => x as u32 as u64,
        0xe2 => p as i32 as u32 as u64,
        0xe3 => p as u32 as u64,
        0xe4 => x as i64 as u64,
        0xe5 => x as u64,
        0xe6 => p as i64 as u64,
        0xe7 => p as u64,
        _ => return Err(Trap),
    })
}

const NUMBER: u32 = 0x100;

/// A number for each kind of operation that can be switched off. The rest only moves values about.
fn kind(op: &Op) -> Option<u32> {
    Some(match op {
        Op::Num(code) => *code as u32,
        Op::Const(..) => NUMBER,
        Op::GlobalGet(_) => 0x101,
        Op::GlobalSet(_) => 0x102,
        Op::MemoryCopy => 0x103,
        Op::MemoryFill => 0x104,
        Op::Select => 0x105,
        Op::If { .. } => 0x106,
        Op::BrIf(_) => 0x107,
        Op::BrTable(_) => 0x108,
        Op::Call(_) => 0x109,
        Op::CallIndirect(_) => 0x10a,
        Op::Store { bytes, .. } => 0x110 + bytes,
        Op::Load { bytes, width, signed, .. } => 0x120 + 4 * bytes + (*width as u32 / 32 - 1) * 2 + *signed as u32,
        _ => return None,
    })
}

/// What a kind of operation does, however wide it is and whichever way round it asks. None for those that only pass values on.
fn class(kind: u32) -> Option<u64> {
    let kind = match kind {
        0x50..=0x5a => kind - 0x0b, // 64 bits as 32
        0x79..=0x8a => kind - 0x12,
        _ => kind,
    };
    Some(match kind {
        0xa7 | 0xac | 0xad | 0xbc..=0xc4 | 0x109 | 0x10a => return None,
        0x45..=0x47 => 0x46,
        0x48..=0x4f => 0x48,
        0x106 | 0x107 => 0x107,
        0x120.. => 0x120 + (kind - 0x120) / 4,
        _ => kind,
    } as u64)
}

pub struct Needed {
    /// In order, for each function.
    pub ops: Vec<Vec<u32>>,
    /// One label for each that computes something: equal if it does the same with results of steps that did the same, BACK steps back.
    pub origins: Vec<u64>,
    pub flow: Vec<u64>,
    pub own_view: Vec<u64>,
    /// Tests that both programs end the same way, and the steps that all of this took.
    pub tests: usize,
    pub steps: u64,
}

/// The operations of `rust` that its tests need. Functions that `library` has too are left out.
pub fn needed(c: &Module, rust: &Module, library: &Module, tests: &[Input]) -> Res<Needed> {
    let (mut c, mut v) = (Machine::new(c)?, Machine::new(rust)?);
    let mut all = vec![];
    for (index, t) in tests.iter().enumerate() {
        let ((want, cost), (end, steps)) = (c.run(t, LONGEST), v.run(t, LONGEST));
        if end.is_some() && end == want {
            all.push(Test { index, steps, end, reach: v.ran.clone(), in_c: c.ran.clone(), cost });
        }
    }
    let agreed = all.len();
    if agreed == 0 {
        return Err("no test that it passes is short enough".into());
    }
    // The C chooses the tests, so that every translation is read by the same ones: first those that reach the most new steps in it for their
    // length, until they reach nearly everything or nothing is new.
    all.sort_by_key(|t| (t.cost, t.index));
    let new = |t: &Test, known: &[bool]| t.in_c.iter().zip(known).filter(|&(now, old)| now & !old).count() as u64;
    let mut known = vec![false; c.steps.len()];
    let (mut suite, mut cost): (Vec<Test>, u64) = (vec![], 0);
    let mut missing = (0..known.len()).filter(|&i| all.iter().any(|t| t.in_c[i])).count() as u64;
    let enough = missing / 20;
    while missing > 0 && (cost < SUITE || missing > enough) {
        let best = (0..all.len()).max_by_key(|&k| (new(&all[k], &known) * 1_000_000 / all[k].cost, std::cmp::Reverse(k))).unwrap();
        let t = all.remove(best);
        missing -= new(&t, &known);
        known.iter_mut().zip(&t.in_c).for_each(|(old, now)| *old |= now);
        cost += t.cost;
        suite.push(t);
    }
    // Then more of the cheap ones, which may show other values.
    for t in all {
        cost += t.cost;
        if suite.len() >= TESTS || cost > SUITE {
            break;
        }
        suite.push(t);
    }
    v.known = (0..v.steps.len()).map(|i| suite.iter().any(|t| t.reach[i])).collect();
    suite.sort_by_key(|t| (t.steps, t.index));

    // Watch every value once. What only passes one on is no work, and what never changes is a number.
    let own: Vec<bool> = rust.code.iter().map(|f| !library.code.contains(f)).collect();
    v.seen = vec![Seen::default(); v.steps.len()];
    for t in &suite {
        v.run(&tests[t.index], t.steps + 200);
    }
    let mut plain = vec![ON; v.steps.len()];
    for (i, seen) in std::mem::take(&mut v.seen).into_iter().enumerate() {
        v.idle[i] = if seen.like.is_none() { 0 } else if !seen.differs[0] { 1 } else if !seen.differs[1] { 2 } else { 0 };
        let Some((like, stores)) = seen.like else { continue };
        if !own[v.steps[i].func] {
            continue;
        }
        if seen.values.len() == 1 {
            (plain[i], v.number[i]) = (SAME, seen.values[0]);
        } else if let Some(&s) = stores.first() {
            (plain[i], v.echo[i]) = (PASS, (s, 1));
        } else if let Some(&from) = seen.back.as_ref().and_then(|b| b.first()) {
            (plain[i], v.echo[i]) = (PASS, from);
        } else if let (true, Some(&from)) = (seen.values.len() == VALUES, like.iter().rfind(|&&(k, _)| k < i).or(like.first())) {
            (plain[i], v.echo[i]) = (PASS, from);
        }
    }
    v.asked = (0..plain.len()).filter(|&i| plain[i] == PASS).map(|i| v.echo[i].0).collect();
    v.asked.sort_unstable();
    v.asked.dedup();
    v.keep.fill(false);
    for k in 0..v.asked.len() {
        let i = v.asked[k];
        v.keep[i] = true;
    }
    v.off.copy_from_slice(&plain);

    let mut spent = 0;
    // Whether the tests that reach any of these operations still end the same.
    let mut passes = |v: &mut Machine, group: &[usize]| {
        let mut now = vec![];
        for k in 0..suite.len() {
            let t = &suite[k];
            if !group.iter().any(|&i| t.reach[i]) {
                continue;
            }
            let (end, took) = v.run(&tests[t.index], t.steps + 200);
            spent += took;
            if end != t.end {
                suite[..=k].rotate_right(1); // what tells most goes first
                return (false, spent);
            }
            now.push((k, v.ran.clone()));
        }
        for (k, reach) in now {
            suite[k].reach = reach;
        }
        (true, spent)
    };
    let counts = |i: usize| v.known[i] && own[v.steps[i].func] && plain[i] != PASS && v.steps[i].op.and_then(kind).is_some();
    let candidates: Vec<usize> = (0..v.steps.len()).filter(|&i| counts(i)).collect();
    let mut matters = vec![false; v.steps.len()];
    let mut read = candidates.is_empty();
    'budget: for size in [256, 128, 64, 32, 16, 8, 4, 2, 1, 1] {
        if size > candidates.len() {
            continue;
        }
        let live: Vec<usize> = candidates.iter().copied().filter(|&i| v.off[i] == plain[i]).collect();
        for from in (0..live.len()).step_by((size / 2).max(1)) {
            let group = &live[from..(from + size).min(live.len())];
            if group.iter().any(|&i| v.off[i] != plain[i]) {
                continue;
            }
            let mut gone = false;
            for way in [FIRST, SECOND, ZERO] {
                group.iter().for_each(|&i| v.off[i] = way);
                let (same, spent) = passes(&mut v, group);
                if spent > BUDGET {
                    break 'budget;
                }
                if same {
                    gone = true;
                    break;
                }
            }
            if !gone {
                group.iter().for_each(|&i| v.off[i] = plain[i]);
            }
            if size == 1 {
                matters[group[0]] = !gone;
            }
        }
        read |= size == 1;
    }
    if !read {
        return Err("too slow to read".into());
    }
    let mut ops = vec![vec![]; rust.code.len()];
    for &i in candidates.iter().filter(|&&i| matters[i]) {
        ops[v.steps[i].func].push(if plain[i] == SAME { NUMBER } else { v.steps[i].op.and_then(kind).unwrap() });
    }
    // Run once more to see what is computed from what.
    let idle = v.idle.clone();
    let mut told = vec![];
    for view in 0..3 {
        v.through = view > 0;
        if view > 0 {
            v.off.copy_from_slice(&plain);
        }
        v.idle = if view == 2 { idle.clone() } else { vec![0; idle.len()] };
        v.trace = Some(BTreeSet::new());
        for t in &suite {
            v.run(&tests[t.index], t.steps + 200);
        }
        let mut from: Vec<Vec<usize>> = vec![vec![]; v.steps.len() + 1];
        v.trace.take().unwrap().into_iter().for_each(|(user, maker)| from[user as usize].push(maker as usize));
        let sort = |i: usize| match i.checked_sub(1) {
            None => 1, // the input
            Some(i) if v.idle[i] > 0 && plain[i] != SAME => 0,
            Some(i) if !own[v.steps[i].func] => 2,
            Some(i) if v.through && matches!(v.steps[i].op, Some(Op::Load { .. } | Op::Store { .. })) && plain[i] != SAME && !v.fresh[i] => 0,
            Some(i) => if plain[i] == SAME { NUMBER as u64 } else { v.steps[i].op.and_then(kind).and_then(class).unwrap_or(0) },
        };
        let mut label: Vec<u64> = (0..from.len()).map(sort).collect();
        for _ in 0..BACK {
            label = (0..from.len())
                .map(|i| {
                    let mut makers: Vec<u64> = from[i].iter().map(|&m| label[m]).collect();
                    makers.sort_unstable();
                    makers.into_iter().fold(sort(i), |h, m| (h.rotate_left(5) ^ m).wrapping_mul(0x9e37_79b9_7f4a_7c15) ^ h >> 29)
                })
                .collect();
        }
        told.push(candidates.iter().filter(|&&i| matters[i] && sort(i + 1) != 0).map(|&i| label[i + 1]).collect::<Vec<u64>>());
    }
    let (own_view, flow, origins) = (told.pop().unwrap(), told.pop().unwrap(), told.pop().unwrap());
    Ok(Needed { ops, origins, flow, own_view, tests: agreed, steps: spent })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::{BTreeMap, HashMap};

    const LOAD: Op = Op::Load { bytes: 1, width: 32, signed: false, offset: 0 };

    fn word(v: u64) -> Op {
        Op::Const(v, 32)
    }

    /// A module that runs `body` with its input at 1024, its output at 8192 and one local.
    fn module(body: Vec<Op>) -> Module {
        Module {
            types: vec![(vec![32, 32], vec![32]), (vec![], vec![32])],
            funcs: vec![0, 1, 1],
            code: vec![(vec![32], body), (vec![], vec![word(1024)]), (vec![], vec![word(8192)])],
            globals: vec![],
            exports: HashMap::from([("run_case".into(), 0), ("in_ptr".into(), 1), ("out_ptr".into(), 2)]),
            table: BTreeMap::new(),
            memory: vec![0; 65536],
        }
    }

    /// out[0] = in[0] + 3, with something between the load and the addition, and something in front.
    fn plus_three(front: Vec<Op>, between: Vec<Op>) -> Module {
        let mut body = front;
        body.extend([word(8192), word(1024), LOAD]);
        body.extend(between);
        body.extend([word(3), Op::Num(0x6a), Op::Store { bytes: 1, offset: 0 }, word(1)]);
        module(body)
    }

    fn tests() -> Vec<Input> {
        (0..30).map(|b| Input { bytes: vec![7 * b, b], cap: 64 }).collect()
    }

    /// The local counts down from `n`.
    fn wait(n: u64) -> Vec<Op> {
        let turn = vec![Op::LocalGet(2), word(1), Op::Num(0x6b), Op::LocalTee(2), Op::BrIf(0)];
        vec![word(n), Op::LocalSet(2), Op::Loop { arity_in: 0, arity_out: 0, body: turn }]
    }

    #[test]
    fn useless_code_goes_and_the_rest_stays() {
        let plain = plus_three(vec![], vec![]);
        let read = |m: &Module| needed(&plain, m, &module(vec![Op::Unreachable]), &tests()).map(|n| (n.ops, n.tests));
        let want: Vec<u32> = [word(0), word(0), LOAD, word(0), Op::Num(0x6a), Op::Store { bytes: 1, offset: 0 }, word(0)].iter().map(|o| kind(o).unwrap()).collect();
        assert_eq!(read(&plain), Ok((vec![want.clone(), vec![], vec![]], 30)));
        // x ^ (in[1] * 85 & 0), and a branch that never runs
        let noise = vec![word(1025), LOAD, word(85), Op::Num(0x6c), word(0), Op::Num(0x71), Op::Num(0x73)];
        let never = vec![word(1025), LOAD, word(99), Op::Num(0x46), Op::If { arity_in: 0, arity_out: 0, then: vec![word(9), Op::Return], other: vec![] }];
        for m in [plus_three(vec![], noise.clone()), plus_three(wait(50), vec![]), plus_three([wait(9), never].concat(), noise)] {
            assert_eq!(read(&m), Ok((vec![want.clone(), vec![], vec![]], 30)));
        }
        assert_eq!(read(&plus_three(wait(1_000_000), vec![])), Err("no test that it passes is short enough".into()));
        assert_eq!(read(&module(vec![word(2)])), Err("no test that it passes is short enough".into()));
    }

    #[test]
    fn a_detour_is_no_work_and_a_hidden_number_is_a_number() {
        const PUT: Op = Op::Store { bytes: 4, offset: 0 };
        const GET: Op = Op::Load { bytes: 4, width: 32, signed: false, offset: 0 };
        let (add, sub, xor) = (|| Op::Num(0x6a), || Op::Num(0x6b), || Op::Num(0x73));
        let plain = plus_three(vec![], vec![]);
        let read = |m: &Module| needed(&plain, m, &module(vec![Op::Unreachable]), &tests()).unwrap().ops[0].clone();
        let want = read(&plain);
        // The value waits at 2000 while something else happens, as it is or upside down.
        let through = |change: Vec<Op>| {
            let undo = change.clone();
            [vec![Op::LocalSet(2), word(2000), Op::LocalGet(2)], change, vec![PUT, word(2000), GET], undo].concat()
        };
        for between in [through(vec![]), through(vec![word(0xffff_ffff), xor()]), vec![word(77), add(), word(5), xor(), word(5), xor(), word(77), sub()]] {
            assert_eq!(read(&plus_three(vec![], between)), want);
        }
        // 3 is 1 + 2, and the 1 comes from memory
        let mut hidden = vec![word(2000), word(1), PUT];
        hidden.extend([word(8192), word(1024), LOAD, word(2000), GET, word(2), add(), add(), Op::Store { bytes: 1, offset: 0 }, word(1)]);
        assert_eq!(read(&module(hidden)), want);
    }

    #[test]
    fn floats_do_what_the_sandbox_does_at_the_edges() {
        let run = |op, a: f64, b: f64| number(op, a.to_bits(), b.to_bits()).ok();
        let nan = 0x7ff8_0000_0000_0000;
        assert_eq!(run(0xa4, -0.0, 0.0), Some((-0.0f64).to_bits()));
        assert_eq!(run(0xa4, 0.0, -0.0), Some((-0.0f64).to_bits()));
        assert_eq!(run(0xa5, -0.0, 0.0), Some(0));
        assert_eq!(run(0xa5, 2.0, 1.0), Some(2f64.to_bits()));
        assert_eq!(run(0xa4, -f64::NAN, 1.0), Some(nan));
        assert_eq!(run(0xa3, 0.0, 0.0), Some(nan));
        assert_eq!(run(0x9e, 2.5, 0.0), Some(2f64.to_bits()));
        assert_eq!(run(0xaa, -2147483648.9, 0.0), Some(0x8000_0000));
        assert_eq!(run(0xaa, 2147483648.0, 0.0), None);
        assert_eq!(run(0xab, -0.9, 0.0), Some(0));
        assert_eq!(run(0xab, -1.0, 0.0), None);
        assert_eq!(run(0xb0, -(2f64.powi(63)), 0.0), Some(1 << 63));
        assert_eq!(run(0xb0, f64::NAN, 0.0), None);
        assert_eq!([run(0xe2, 1e300, 0.0), run(0xe3, -5.0, 0.0), run(0xe6, f64::NAN, 0.0)], [Some(0x7fff_ffff), Some(0), Some(0)]);
    }
}
