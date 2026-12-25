//! Asks one question: is there any input on which the C is defined and the Rust does something else? Either it finds that
//! input, or it writes a certificate that there is none. Checking a certificate rebuilds the same circuit from the two
//! modules and replays the proof, with no search at all.

use crate::aig::{Aig, Lit, FALSE, TRUE};
use crate::sat::{self, cone, reduce, Answer, Checker, Pass, Proof, Solver, ACTIVE, LEMMA, NONE};
use crate::sym::{below, below_signed, Oracle, Run, State, Word};
use crate::wasm::{decode, essence, Module, Res};
use std::collections::BTreeSet;
use std::time::{Duration, Instant};

/// What Quench's harness gives a program: up to 4096 bytes and an output capacity.
#[derive(Clone, Debug, PartialEq)]
pub struct Input {
    pub bytes: Vec<u8>,
    pub cap: u32,
}

/// The inputs a proof speaks about.
#[derive(Clone, Debug, PartialEq)]
pub enum Domain {
    /// Every input of up to this many bytes, at every output capacity.
    UpTo(u32),
    /// Every input that equals `base` outside bytes `from..to`, where anything goes. The capacity is the example's.
    Around { base: Vec<u8>, cap: u32, from: u32, to: u32 },
}

impl Domain {
    fn valid(&self) -> bool {
        match self {
            Domain::UpTo(n) => *n <= BUFFER,
            Domain::Around { base, from, to, .. } => from < to && *to as usize <= base.len() && base.len() <= BUFFER as usize,
        }
    }
    pub fn json(&self) -> String {
        match self {
            Domain::UpTo(n) => format!("\"bytes\":{n}"),
            Domain::Around { base, cap, from, to } => {
                format!("\"around\":\"{}\",\"cap\":{cap},\"from\":{from},\"to\":{to}", base.iter().map(|b| format!("{b:02x}")).collect::<String>())
            }
        }
    }
    /// Which bytes are unknown, and how many wires hold the length and the capacity.
    fn shape(&self) -> (std::ops::Range<usize>, usize, usize) {
        match self {
            Domain::UpTo(n) => (0..*n as usize, (32 - n.leading_zeros()) as usize, CAPACITY),
            Domain::Around { from, to, .. } => (*from as usize..*to as usize, 0, 0),
        }
    }
    /// The value of the i-th circuit input on a concrete input. Wires come in this order: bytes, length, capacity.
    fn wire(&self, i: usize, p: &Input) -> bool {
        let (free, digits, _) = self.shape();
        let bytes = 8 * free.len();
        if i < bytes {
            p.bytes.get(free.start + i / 8).is_some_and(|b| b >> (i % 8) & 1 == 1)
        } else if i < bytes + digits {
            p.bytes.len() >> (i - bytes) & 1 == 1
        } else {
            p.cap.min(BUFFER + 1) >> (i - bytes - digits) & 1 == 1
        }
    }
    /// The concrete input that an assignment of the wires stands for.
    fn read(&self, value: &dyn Fn(usize) -> bool) -> Input {
        let (free, digits, _) = self.shape();
        let bits = |from: usize, count: usize| (0..count).fold(0u64, |v, i| v | (value(from + i) as u64) << i);
        let filled: Vec<u8> = (0..free.len()).map(|i| bits(8 * i, 8) as u8).collect();
        match self {
            Domain::UpTo(n) => Input {
                bytes: filled[..(bits(8 * free.len(), digits) as usize).min(*n as usize)].to_vec(),
                cap: bits(8 * free.len() + digits, CAPACITY) as u32,
            },
            Domain::Around { base, cap, .. } => Input { bytes: [&base[..free.start], &filled, &base[free.end..]].concat(), cap: *cap },
        }
    }
}

const BUFFER: u32 = 4096;
/// Wires for the output capacity. The harness refuses any capacity over 4096 before either program runs, so 13 bits show
/// all there is to see, and larger numbers count as 4097.
const CAPACITY: usize = 13;
/// The largest circuit a checker accepts. Proving one this size takes over a gigabyte, checking it a tenth of that.
pub const MAX_GATES: usize = 1 << 22;
const MAGIC: &[u8; 8] = b"QUENCHP1"; // change it whenever sym.rs could build a different circuit

fn number(v: u32) -> Vec<Lit> {
    (0..32).map(|i| v >> i & 1).collect()
}

pub struct Side {
    pub when: Lit,
    pub rc: Vec<Lit>,
    pub out: Vec<[Lit; 8]>,
}

pub struct Question {
    pub g: Aig,
    /// True exactly on inputs that show a difference, or that the construction failed to cover.
    pub root: Lit,
    pub c: Side,
    pub rust: Side,
}

/// Build the circuit for every input in the domain and every output capacity.
pub fn question(c: &Module, rust: &Module, domain: &Domain, mut g: Aig, oracle: &mut dyn Oracle, seen: &[Input]) -> Res<Question> {
    if !domain.valid() {
        return Err("no such inputs".into());
    }
    let words = g.words;
    let wires = |g: &mut Aig, count: usize| -> Vec<Lit> {
        (0..count)
            .map(|_| {
                let i = g.inputs.len();
                let column: Vec<u64> =
                    (0..words).map(|k| (0..64).fold(0, |w, b| w | (domain.wire(i, &seen[k * 64 + b]) as u64) << b)).collect();
                g.input(&column)
            })
            .collect()
    };
    let (free, digits, capacity) = domain.shape();
    let raw = wires(&mut g, 8 * free.len());
    let len = wires(&mut g, digits);
    let mut cap = wires(&mut g, capacity);
    cap.resize(32, FALSE);
    if let Domain::Around { cap: fixed, .. } = domain {
        cap = number(*fixed);
    }
    let raw: Vec<[Lit; 8]> = raw.chunks(8).map(|b| b.try_into().unwrap()).collect();
    // The sandbox clears memory before each run, so bytes past the end are zero.
    let (len, input) = match domain {
        Domain::Around { base, .. } => {
            let mut input: Vec<[Lit; 8]> = base.iter().map(|&b| std::array::from_fn(|j| (b >> j & 1) as Lit)).collect();
            input[free].copy_from_slice(&raw);
            (number(base.len() as u32), input)
        }
        Domain::UpTo(n) => {
            // Lengths above n mean n, so every setting of the wires is a real input.
            let most = number(*n)[..digits].to_vec();
            let over = below(&mut g, &most, &len);
            let mut len: Vec<Lit> = len.iter().zip(&most).map(|(&l, &m)| g.mux(over, m, l)).collect();
            len.resize(32, FALSE);
            let input = raw.iter().enumerate().map(|(i, b)| {
                let inside = below(&mut g, &number(i as u32), &len);
                std::array::from_fn(|j| g.and(b[j], inside))
            });
            let input = input.collect();
            (len, input)
        }
    };

    let mut cut = FALSE;
    let mut side = |g: &mut Aig, m: &Module, when: Lit| -> Res<Side> {
        let mut run = Run::new(g, oracle, m);
        let mut fixed = |name: &str| -> Res<u32> {
            let s = run.start(TRUE);
            match run.export(name, vec![], s)?.map(|s| s.stack) {
                Some(v) if matches!(v[..], [Word::Known(..)]) => Ok(match v[0] {
                    Word::Known(at, _) => at as u32,
                    _ => unreachable!(),
                }),
                _ => Err("buffer address is not fixed".into()),
            }
        };
        let (from, to) = (fixed("in_ptr")?, fixed("out_ptr")?);
        if from.max(to) as u64 + BUFFER as u64 > m.memory.len() as u64 {
            return Err("buffer outside memory".into());
        }
        let mut s = run.start(when);
        for (i, &b) in input.iter().enumerate() {
            run.write(&mut s, from + i as u32, b);
        }
        let end: Option<State> = run.export("run_case", vec![Word::from_bits(len.clone()), Word::from_bits(cap.clone())], s)?;
        cut = run.g.or(cut, run.cut);
        Ok(match end {
            None => Side { when: FALSE, rc: vec![FALSE; 32], out: vec![] },
            Some(s) => Side {
                when: s.when,
                rc: s.stack.last().filter(|w| w.width() == 32).ok_or("run_case must return an i32")?.bits(),
                out: (0..BUFFER).map(|k| s.mem.byte(&m.memory, to + k)).collect(),
            },
        })
    };
    let c = side(&mut g, c, TRUE)?;
    if c.when == FALSE {
        return Err("the C is undefined on every such input".into());
    }
    // The Rust only has to match where the C is defined.
    let rust = side(&mut g, rust, c.when)?;

    let mut differ = FALSE;
    for (&a, &b) in c.rc.iter().zip(&rust.rc) {
        let d = g.xor(a, b);
        differ = g.or(differ, d);
    }
    for (k, (a, b)) in c.out.iter().zip(&rust.out).enumerate() {
        let mut d = FALSE;
        for (&x, &y) in a.iter().zip(b) {
            let e = g.xor(x, y);
            d = g.or(d, e);
        }
        if d != FALSE {
            // Only out[..min(rc, cap)] can be seen.
            let at = number(k as u32);
            let (returned, room) = (below_signed(&mut g, &at, &c.rc), below(&mut g, &at, &cap));
            let shown = g.and(returned, room);
            let d = g.and(shown, d);
            differ = g.or(differ, d);
        }
    }
    let lost = g.and(c.when, rust.when ^ 1); // the Rust trapped
    let wrong = g.and(rust.when, differ);
    let root = g.or(lost, wrong);
    let root = g.or(root, cut);
    if g.full {
        return Err("too large".into());
    }
    Ok(Question { g, root, c, rust })
}

/// Answers the executor's questions by looking at simulated inputs first and searching only when they do not settle it.
/// It notes every answer, because a checker will need them.
struct Search {
    solver: Solver,
    notes: Vec<u32>,
    open: usize,
    queue: Vec<u32>,
    slot: usize,
    budget: u64,
}

impl Search {
    fn learn(&mut self, g: &mut Aig, values: &[bool]) {
        let (fixed, spare) = (48 * g.words, 16 * g.words);
        g.set_pattern(fixed + self.slot % spare, values);
        self.slot += 1;
    }
    fn on_time(&self) -> Res<()> {
        if self.solver.late() { Err("out of time".into()) } else { Ok(()) }
    }
}

impl Oracle for Search {
    fn every(&mut self, g: &mut Aig, when: Lit, word: &[Lit]) -> Res<bool> {
        let free: Vec<Lit> = word.iter().copied().filter(|&l| l > TRUE).collect();
        let mut seen = BTreeSet::new();
        for k in 0..g.words {
            let mut on = g.sim_word(when, k);
            let columns: Vec<u64> = free.iter().map(|&l| g.sim_word(l, k)).collect();
            while on != 0 {
                let b = on.trailing_zeros();
                on &= on - 1;
                seen.insert(columns.iter().enumerate().fold(0u32, |v, (i, c)| v | ((c >> b & 1) as u32) << i));
            }
        }
        let yes = seen.len() * 8 >= (1 << free.len()) * 5;
        self.notes.push(yes as u32);
        Ok(yes)
    }

    fn another(&mut self, g: &mut Aig, when: Lit, word: &[Lit], found: &[(Lit, u32)]) -> Res<Option<u32>> {
        if found.is_empty() {
            self.on_time()?;
            self.open = self.notes.len();
            self.notes.push(0);
            let mut set = BTreeSet::new();
            for k in 0..g.words {
                let mut on = g.sim_word(when, k);
                let columns: Vec<u64> = if on != 0 { word.iter().map(|&l| g.sim_word(l, k)).collect() } else { vec![] };
                while on != 0 {
                    let b = on.trailing_zeros();
                    on &= on - 1;
                    set.insert(columns.iter().enumerate().fold(0u32, |v, (i, c)| v | ((c >> b & 1) as u32) << i));
                }
            }
            self.queue = set.into_iter().rev().collect();
        }
        let next = match self.queue.pop() {
            Some(v) => Some(v),
            None if found.iter().any(|f| f.0 == TRUE) => None,
            None => {
                let mut assume: Vec<Lit> = found.iter().map(|f| f.0 ^ 1).filter(|&l| l != TRUE).collect();
                if when != TRUE {
                    assume.insert(0, when);
                }
                match self.solver.ask(g, &assume, self.budget) {
                    Answer::Impossible(_) => None,
                    Answer::GaveUp => {
                        self.on_time()?;
                        return Err("could not settle an address".into());
                    }
                    Answer::Possible(values) => {
                        self.on_time()?;
                        self.learn(g, &values);
                        Some(word.iter().enumerate().fold(0u32, |v, (i, &l)| v | ((values[(l >> 1) as usize] ^ (l & 1 == 1)) as u32) << i))
                    }
                }
            }
        };
        if let Some(v) = next {
            self.notes.push(v);
            self.notes[self.open] += 1;
        }
        Ok(next)
    }

    fn possible(&mut self, g: &mut Aig, when: Lit) -> Res<bool> {
        self.on_time()?;
        let yes = (0..g.words).any(|k| g.sim_word(when, k) != 0)
            || match self.solver.ask(g, &[when], self.budget) {
                Answer::Impossible(_) => false,
                Answer::Possible(values) => {
                    self.learn(g, &values);
                    true
                }
                Answer::GaveUp => true, // go round once more; the step limit ends a hopeless case
            };
        self.notes.push(yes as u32);
        Ok(yes)
    }
}

/// Reads the noted answers back.
struct Replay<'a> {
    notes: &'a [u32],
    at: usize,
    left: u32,
}

impl Replay<'_> {
    fn next(&mut self) -> Res<u32> {
        self.at += 1;
        self.notes.get(self.at - 1).copied().ok_or("the certificate ends early".into())
    }
    fn yes(&mut self) -> Res<bool> {
        match self.next()? {
            0 => Ok(false),
            1 => Ok(true),
            _ => Err("a note that is neither yes nor no".into()),
        }
    }
}

impl Oracle for Replay<'_> {
    fn another(&mut self, _: &mut Aig, _: Lit, _: &[Lit], found: &[(Lit, u32)]) -> Res<Option<u32>> {
        if found.is_empty() {
            self.left = self.next()?;
        }
        if self.left == 0 {
            return Ok(None);
        }
        self.left -= 1;
        self.next().map(Some)
    }
    fn possible(&mut self, _: &mut Aig, _: Lit) -> Res<bool> {
        self.yes()
    }
    fn every(&mut self, _: &mut Aig, _: Lit, _: &[Lit]) -> Res<bool> {
        self.yes()
    }
}

pub enum Outcome {
    Proved(Vec<u8>),
    /// A real input on which they differ.
    Broken(Input),
    Stopped(String),
}

#[derive(Default, Debug, Clone)]
pub struct Stats {
    pub gates: usize,
    pub lemmas: usize,
    pub build_ms: u128,
    pub solve_ms: u128,
    pub conflicts: u64,
    pub steps: u64,
}

/// Inputs to simulate: the examples, then a mix that reaches ordinary and awkward cases.
fn samples(domain: &Domain, count: usize, examples: &[Input]) -> Vec<Input> {
    if let Domain::Around { base, from, to, .. } = domain {
        // The part that varies is sampled like a short input of its own.
        let (from, to) = (*from as usize, *to as usize);
        let inside: Vec<Input> = examples.iter().filter(|e| e.bytes.len() >= to).map(|e| Input { bytes: e.bytes[from..to].to_vec(), cap: e.cap }).collect();
        let parts = samples(&Domain::UpTo((to - from) as u32), count, &inside);
        return parts
            .into_iter()
            .map(|mut p| {
                p.bytes.resize(to - from, b'0');
                Input { bytes: [&base[..from], &p.bytes, &base[to..]].concat(), cap: p.cap }
            })
            .collect();
    }
    let n = domain.shape().0.len();
    let mut seed = 0x51_7c_c1_b7_27_22_0a_95u64;
    let mut rnd = move |k: usize| {
        seed ^= seed << 13;
        seed ^= seed >> 7;
        seed ^= seed << 17;
        (seed >> 24) as usize % k.max(1)
    };
    let mut out: Vec<Input> = examples.iter().filter(|e| e.bytes.len() <= n).take(count / 2).cloned().collect();
    let mut alphabet: Vec<u8> = examples.iter().flat_map(|e| e.bytes.iter().copied()).collect();
    alphabet.extend([0, 1, 9, 10, 13, 32, 34, 37, 42, 45, 46, 47, 48, 49, 57, 58, 63, 65, 90, 91, 92, 93, 97, 122, 123, 127, 128, 192, 255]);
    while out.len() < count {
        let len = if rnd(4) > 0 { n } else { rnd(n + 1) };
        let mode = rnd(4);
        let mut bytes: Vec<u8> = (0..len)
            .map(|_| match mode {
                0 => rnd(256) as u8,
                1 => alphabet[rnd(alphabet.len())],
                2 => [0, 1, 0x7f, 0x80, 0xff, 0xc0, 0x3f, 4][rnd(8)],
                _ => if rnd(3) == 0 { rnd(256) as u8 } else { alphabet[rnd(alphabet.len())] },
            })
            .collect();
        if !examples.is_empty() && rnd(3) == 0 {
            // A shortened, slightly damaged example keeps real structure.
            bytes = examples[rnd(examples.len())].bytes.clone();
            bytes.truncate(len);
            if !bytes.is_empty() {
                let i = rnd(bytes.len());
                bytes[i] = alphabet[rnd(alphabet.len())];
            }
        }
        let cap = match rnd(4) {
            0 => rnd(40) as u32,
            1 => rnd(4200) as u32,
            _ => BUFFER,
        };
        out.push(Input { bytes, cap });
    }
    out
}

/// `effort` bounds the search in steps and `gates` its memory, so every machine gives the same answer as long as `limit`
/// is not reached.
pub fn prove(c_wasm: &[u8], rust_wasm: &[u8], domain: &Domain, examples: &[Input], limit: Duration, effort: u64, gates: usize) -> Res<(Outcome, Stats)> {
    let (c, rust) = (decode(c_wasm)?, decode(rust_wasm)?);
    let begin = Instant::now();
    let end = begin + limit;
    let words = ACTIVE;
    if !domain.valid() {
        return Err("no such inputs".into());
    }
    let seen = samples(domain, 64 * words, examples);
    let mut search = Search { solver: Solver::new(Some(end), effort), notes: vec![], open: 0, queue: vec![], slot: 0, budget: 200_000 };
    let mut g = Aig::new(gates.min(MAX_GATES), words);
    g.allowed = g.allowed.min(effort);
    let q = match question(&c, &rust, domain, g, &mut search, &seen) {
        Ok(q) => q,
        Err(e) => return Ok((Outcome::Stopped(e), Stats { build_ms: begin.elapsed().as_millis(), ..Default::default() })),
    };
    let (mut g, mut root) = (q.g, q.root);
    let mut stats = Stats { gates: g.len(), build_ms: begin.elapsed().as_millis(), ..Default::default() };
    let built = Instant::now();
    let done = |outcome, mut stats: Stats, s: &Solver| {
        stats.solve_ms = built.elapsed().as_millis();
        stats.conflicts = s.conflicts;
        stats.steps = s.steps;
        Ok((outcome, stats))
    };
    let Search { mut solver, notes, .. } = search;
    for k in 0..words {
        let w = g.sim_word(root, k);
        if w != 0 {
            let b = w.trailing_zeros();
            let input = domain.read(&|i| g.sim_word(g.inputs[i] << 1, k) >> b & 1 == 1);
            return done(Outcome::Broken(input), stats, &solver);
        }
    }
    // A quick look first: when the programs differ, an input often turns up at once.
    if root != FALSE {
        if let Answer::Possible(values) = solver.ask(&g, &[root], 500) {
            let input = domain.read(&|i| values[g.inputs[i] as usize]);
            return done(Outcome::Broken(input), stats, &solver);
        }
    }
    // Rebuild smaller and smaller circuits, with more patience each time, until the root is plainly never true.
    let (mut passes, mut budget) = (vec![], 300);
    while root != FALSE {
        match reduce(&mut solver, &g, root, budget) {
            sat::Outcome::Reduced(pass, smaller, now) => {
                passes.push(pass);
                (g, root) = (smaller, now);
            }
            sat::Outcome::Possible(input) => return done(Outcome::Broken(domain.read(&|i| input[i])), stats, &solver),
            sat::Outcome::GaveUp => return done(Outcome::Stopped("out of time".into()), stats, &solver),
        }
        budget *= 8;
    }
    stats.lemmas = passes.iter().map(|p| p.proof.len()).sum();
    let cert = pack(c_wasm, rust_wasm, domain, &notes, &passes)?;
    done(Outcome::Proved(cert), stats, &solver)
}

#[derive(Debug, Clone)]
pub struct Report {
    pub domain: Domain,
    pub gates: usize,
    pub lemmas: usize,
}

/// Accepts only if the proof shows, for these exact two modules, that no input in the domain it names tells them apart.
pub fn check(c_wasm: &[u8], rust_wasm: &[u8], cert: &[u8]) -> Res<Report> {
    let mut r = cert.strip_prefix(MAGIC).ok_or("not a Quench proof")?;
    for m in [c_wasm, rust_wasm] {
        r = r.strip_prefix(&sha256(&essence(m)?)).ok_or("the proof is about different programs")?;
    }
    let r = &mut r;
    let domain = match varint(r)? {
        0 => Domain::UpTo(varint(r)?),
        1 => {
            let base = (0..varint(r)?.min(BUFFER + 1)).map(|_| varint(r).map(|b| b as u8)).collect::<Res<_>>()?;
            Domain::Around { base, cap: varint(r)?, from: varint(r)?, to: varint(r)? }
        }
        _ => return Err("unknown kind of claim".into()),
    };
    let count = varint(r)?;
    if count as usize > r.len() {
        return Err("bad note count".into());
    }
    let notes: Vec<u32> = (0..count).map(|_| varint(r)).collect::<Res<_>>()?;
    let mut replay = Replay { notes: &notes, at: 0, left: 0 };
    let q = question(&decode(c_wasm)?, &decode(rust_wasm)?, &domain, Aig::new(MAX_GATES, 0), &mut replay, &[])?;
    if replay.at != notes.len() {
        return Err("unused notes".into());
    }
    let (mut g, mut root, mut lemmas) = (q.g, q.root, 0);
    let gates = g.len();
    for _ in 0..varint(r)? {
        let more;
        (g, root, more) = rebuild(&g, root, r)?;
        lemmas += more as usize;
    }
    if !r.is_empty() {
        return Err("trailing data".into());
    }
    if root != FALSE {
        return Err("the proof does not reach the conclusion".into());
    }
    Ok(Report { domain, gates, lemmas })
}

/// Repeat one pass of `reduce`: build the circuit again, and where the proof says that a new gate equals an older wire,
/// check that and use the older one.
fn rebuild(old: &Aig, root: Lit, r: &mut &[u8]) -> Res<(Aig, Lit, u32)> {
    let mut g = Aig::new(MAX_GATES, 0);
    let mut map = vec![FALSE; old.len()];
    for &i in &old.inputs {
        map[i as usize] = g.input(&[]);
    }
    let mut same: Vec<Lit> = (0..g.len() as u32).map(|v| v << 1).collect();
    let (mut checker, mut near) = (Checker::default(), 0);
    let mut merges = varint(r)?;
    let mut next = if merges > 0 { varint(r)? } else { 0 };
    for (at, v) in cone(old, root).into_iter().enumerate() {
        let wire = |l: Lit| map[(l >> 1) as usize] ^ (l & 1);
        let before = g.len();
        let w = g.and(wire(old.a[v as usize]), wire(old.b[v as usize]));
        if g.full {
            return Err("too large".into());
        }
        if g.len() == before {
            map[v as usize] = same[(w >> 1) as usize] ^ (w & 1);
            continue;
        }
        let mut now = w;
        if merges > 0 && next == at as u32 {
            read_lemmas(&g, &mut checker, &mut near, r)?;
            now = unsigned_from(varint(r)?, w);
            let (to, back) = (read_name(&checker, r)?, read_name(&checker, r)?);
            if now >= w || !checker.implies(to, w, now) || !checker.implies(back, now, w) {
                return Err(format!("gate {at} is not shown to equal another"));
            }
            merges -= 1;
            if merges > 0 {
                next = next.checked_add(varint(r)?).ok_or("bad position")?;
            }
        }
        same.push(now);
        map[v as usize] = now;
    }
    if merges > 0 {
        return Err("a merge at a gate that is not there".into());
    }
    let mut root = map[(root >> 1) as usize] ^ (root & 1);
    if varint(r)? != 0 {
        read_lemmas(&g, &mut checker, &mut near, r)?;
        if !checker.implies(read_name(&checker, r)?, root, FALSE) {
            return Err("the proof does not reach the conclusion".into());
        }
        root = FALSE;
    }
    Ok((g, root, checker.len()))
}

fn read_lemmas(g: &Aig, checker: &mut Checker, near: &mut u32, r: &mut &[u8]) -> Res<()> {
    let (mut lits, mut hints) = (vec![], vec![]);
    for _ in 0..varint(r)? {
        lits.clear();
        hints.clear();
        for _ in 0..varint(r)? {
            *near = unsigned_from(varint(r)?, *near);
            lits.push(*near);
        }
        *near = lits.first().copied().unwrap_or(*near);
        let id = checker.len();
        for _ in 0..varint(r)? {
            let h = varint(r)?;
            hints.push(if h & 1 == 0 { unsigned_from(h >> 1, near.wrapping_mul(2)) } else { LEMMA | id.checked_sub(h >> 1).ok_or("bad hint")? });
        }
        checker.add(g, &lits, &hints).map_err(|e| format!("step {id}: {e}"))?;
    }
    Ok(())
}

/// A lemma by its distance back, or none.
fn read_name(checker: &Checker, r: &mut &[u8]) -> Res<Option<u32>> {
    Ok(match varint(r)? {
        0 => None,
        back => Some(checker.len().checked_sub(back).ok_or("names a lemma that is not there")?),
    })
}

fn pack(c_wasm: &[u8], rust_wasm: &[u8], domain: &Domain, notes: &[u32], passes: &[Pass]) -> Res<Vec<u8>> {
    let mut out = MAGIC.to_vec();
    out.extend(sha256(&essence(c_wasm)?));
    out.extend(sha256(&essence(rust_wasm)?));
    match domain {
        Domain::UpTo(n) => [0, *n].iter().for_each(|&v| put(&mut out, v)),
        Domain::Around { base, cap, from, to } => {
            [1, base.len() as u32].iter().for_each(|&v| put(&mut out, v));
            base.iter().for_each(|&b| put(&mut out, b as u32));
            [*cap, *from, *to].iter().for_each(|&v| put(&mut out, v));
        }
    }
    put(&mut out, notes.len() as u32);
    notes.iter().for_each(|&v| put(&mut out, v));
    put(&mut out, passes.len() as u32);
    for pass in passes {
        let (mut sent, mut near, mut last) = (0, 0, 0);
        // Everything up to the newest lemma a conclusion needs, then the names of the lemmas it needs.
        let mut lemmas_for = |out: &mut Vec<u8>, needs: &[u32]| {
            let upto = needs.iter().filter(|&&id| id != NONE).map(|id| id + 1).max().unwrap_or(0).max(sent);
            put(out, upto - sent);
            (sent..upto).for_each(|id| put_lemma(out, &pass.proof, id, &mut near));
            sent = upto;
            needs.iter().map(|&id| if id == NONE { 0 } else { upto - id }).collect::<Vec<u32>>()
        };
        put(&mut out, pass.merges.len() as u32);
        for &(at, gate, to, needs) in &pass.merges {
            put(&mut out, at - last);
            last = at;
            let names = lemmas_for(&mut out, &needs);
            put(&mut out, distance(to, gate));
            names.into_iter().for_each(|n| put(&mut out, n));
        }
        put(&mut out, pass.end.is_some() as u32);
        if let Some(id) = pass.end {
            let names = lemmas_for(&mut out, &[id]);
            put(&mut out, names[0]);
        }
    }
    Ok(out)
}

fn put_lemma(out: &mut Vec<u8>, proof: &Proof, id: u32, near: &mut u32) {
    let (lits, hints) = (proof.clause(id), proof.hints(id));
    put(out, lits.len() as u32);
    for &l in lits {
        put(out, distance(l, *near));
        *near = l;
    }
    *near = lits.first().copied().unwrap_or(*near);
    put(out, hints.len() as u32);
    for &h in hints {
        put(out, if h & LEMMA != 0 { (id - (h ^ LEMMA)) << 1 | 1 } else { distance(h, near.wrapping_mul(2)) << 1 });
    }
}

/// Numbers in a proof are mostly close to each other, so they are written as signed distances.
fn distance(v: u32, from: u32) -> u32 {
    let d = v.wrapping_sub(from) as i32;
    (d << 1 ^ d >> 31) as u32
}
fn unsigned_from(d: u32, from: u32) -> u32 {
    from.wrapping_add(d >> 1 ^ 0u32.wrapping_sub(d & 1))
}

fn put(out: &mut Vec<u8>, mut v: u32) {
    while v > 127 {
        out.push(v as u8 | 128);
        v >>= 7;
    }
    out.push(v as u8);
}

fn varint(r: &mut &[u8]) -> Res<u32> {
    let (mut v, mut s) = (0u64, 0);
    loop {
        let (&b, rest) = r.split_first().ok_or("the certificate ends early")?;
        *r = rest;
        v |= ((b & 127) as u64) << s;
        if b & 128 == 0 {
            return u32::try_from(v).map_err(|_| "number too large".into());
        }
        s += 7;
        if s > 28 {
            return Err("number too large".into());
        }
    }
}

/// What each program does on one concrete input according to the circuit, for comparing it with the real sandbox.
pub fn evaluate(q: &Question, domain: &Domain, input: &Input) -> [Option<(i32, Vec<u8>)>; 2] {
    let v = q.g.eval(|i| domain.wire(i, input));
    let on = |l: Lit| v[(l >> 1) as usize] ^ (l & 1 == 1);
    [&q.c, &q.rust].map(|s| {
        on(s.when).then(|| {
            let rc = s.rc.iter().enumerate().fold(0u32, |v, (i, &l)| v | (on(l) as u32) << i) as i32;
            let seen = rc.max(0).min(input.cap as i32).min(BUFFER as i32) as usize;
            (rc, s.out[..seen].iter().map(|b| b.iter().enumerate().fold(0u8, |v, (i, &l)| v | (on(l) as u8) << i)).collect())
        })
    })
}

/// The circuit with search-made notes, for tests.
pub fn build(c_wasm: &[u8], rust_wasm: &[u8], domain: &Domain, examples: &[Input], limit: Duration) -> Res<Question> {
    let words = ACTIVE;
    let seen = samples(domain, 64 * words, examples);
    let mut search =
        Search { solver: Solver::new(Some(Instant::now() + limit), u64::MAX), notes: vec![], open: 0, queue: vec![], slot: 0, budget: 200_000 };
    question(&decode(c_wasm)?, &decode(rust_wasm)?, domain, Aig::new(MAX_GATES, words), &mut search, &seen)
}

pub fn sha256(data: &[u8]) -> [u8; 32] {
    // Constants are the fractional parts of the roots of the first primes, computed instead of copied.
    let mut primes = vec![];
    let mut p = 2u64;
    while primes.len() < 64 {
        if primes.iter().all(|q| p % q != 0) {
            primes.push(p);
        }
        p += 1;
    }
    let root = |p: u64, cube: bool| {
        // Largest x with x^k <= p * 2^(32k), by bisection.
        let (mut lo, mut hi) = (0u128, 1u128 << 36);
        while lo + 1 < hi {
            let m = (lo + hi) / 2;
            let fits = if cube { m * m * m <= (p as u128) << 96 } else { m * m <= (p as u128) << 64 };
            if fits { lo = m } else { hi = m }
        }
        lo as u32
    };
    let k: Vec<u32> = primes.iter().map(|&p| root(p, true)).collect();
    let mut h: Vec<u32> = primes[..8].iter().map(|&p| root(p, false)).collect();
    let mut msg = data.to_vec();
    msg.push(0x80);
    while msg.len() % 64 != 56 {
        msg.push(0);
    }
    msg.extend((data.len() as u64 * 8).to_be_bytes());
    for block in msg.chunks(64) {
        let mut w: Vec<u32> = block.chunks(4).map(|b| u32::from_be_bytes(b.try_into().unwrap())).collect();
        for i in 16..64 {
            let (a, b) = (w[i - 15], w[i - 2]);
            let s0 = a.rotate_right(7) ^ a.rotate_right(18) ^ a >> 3;
            let s1 = b.rotate_right(17) ^ b.rotate_right(19) ^ b >> 10;
            w.push(w[i - 16].wrapping_add(s0).wrapping_add(w[i - 7]).wrapping_add(s1));
        }
        let mut v = h.clone();
        for i in 0..64 {
            let (a, e) = (v[0], v[4]);
            let t1 = v[7]
                .wrapping_add(e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25))
                .wrapping_add(e & v[5] ^ !e & v[6])
                .wrapping_add(k[i])
                .wrapping_add(w[i]);
            let t2 = (a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22)).wrapping_add(a & v[1] ^ a & v[2] ^ v[1] & v[2]);
            v.rotate_right(1);
            v[4] = v[4].wrapping_add(t1);
            v[0] = t1.wrapping_add(t2);
        }
        h.iter_mut().zip(&v).for_each(|(x, y)| *x = x.wrapping_add(*y));
    }
    let mut out = [0; 32];
    out.chunks_mut(4).zip(&h).for_each(|(o, x)| o.copy_from_slice(&x.to_be_bytes()));
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hash_matches_the_standard() {
        let hex = |b: [u8; 32]| b.iter().map(|x| format!("{x:02x}")).collect::<String>();
        assert_eq!(hex(sha256(b"abc")), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        assert_eq!(hex(sha256(b"")), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        assert_eq!(hex(sha256(&[b'a'; 119])), "31eba51c313a5c08226adf18d4a359cfdfd8d2e816b13f4af952f7ea6584dcfb");
    }
}
