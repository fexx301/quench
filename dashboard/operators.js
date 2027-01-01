'use strict';
// Six-step operator journey. Static content, a device-local checklist and a read of /api/summary.
// Nothing here asks for keys, signs, or sends anything anywhere.
const get = id => document.getElementById(id);
const docs = 'https://github.com/fexx301/quench/blob/main/docs/';
const STEPS = ['Understand the role', 'Prerequisites', 'Configure', 'Local rehearsal', 'Join testnet', 'Verify participation'];
const INSTALL = [
  'git clone https://github.com/fexx301/quench && cd quench',
  'python3 -m venv .venv && source .venv/bin/activate',
  'python -m pip install -e ".[dev]"',
  'rustup show   # installs the pinned toolchain',
  'cargo build --manifest-path engine/Cargo.toml --release --locked --offline',
  'cargo build --manifest-path prover/Cargo.toml --release --locked --offline'
].join('\n');
const BASE = [
  ['OS', 'Linux or macOS to develop. An isolated Linux host for live work, because it compiles code from strangers.'],
  ['Python', '3.11 or later'],
  ['Rust', 'rustup. The repo pins the toolchain and the wasm32 target.'],
];
const ROLES = {
  translator: {
    glance: {
      does: 'Turns one bounded C function into safe Rust, commits to its hash, then discloses it.',
      earns: 'Surviving modules split 70% of the job fee and get their bond back.',
      risks: 'A 0.01 test TAO bond per job. A kill in the window pays it to the breaker. A kill in the audit burns it.',
      needs: 'A registered UID on SN692. With --relay no server and no open port. A model provider is optional. Escrow jobs need a linked test EVM address.'
    },
    intro: 'A customer posts a C function and a fee. You translate it, commit to the hash, bond and disclose. Two validators must accept the compiled module. Breakers then get a window to find an input where your Rust and the C disagree. If your module survives the window and the audit, you share 70% of the fee. If it is killed, you lose the bond.',
    req: [...BASE,
      ['Model', 'Optional. Add --strategy rules to translate with fixed rules, no key and no cost per job. A model usually earns a higher quality score. Any OpenAI-compatible endpoint works (QUENCH_LLM_BASE, QUENCH_LLM_MODEL, QUENCH_LLM_KEY). It receives the C source, and calls cost money.'],
      ['Machine', 'Estimate: 2 vCPU / 4 GB is enough, since the model runs at the provider. Not a benchmarked minimum.']],
    configure: INSTALL + '\nexport QUENCH_LLM_BASE=https://openrouter.ai/api/v1   # the default\nexport QUENCH_LLM_MODEL=YOUR_MODEL\nexport QUENCH_LLM_KEY=...   # keep it in your shell, never in the repo',
    rehearse: ['Run the gate and a one-second break locally. This uses a supplied candidate, so there is no model call and no wallet. Expect “gate: ACCEPTED”.',
      'quench translate examples/add.c --fn add --candidate examples/add.rs --break-seconds 1'],
    join: ['Register a hotkey on testnet SN692 and start. With --relay the miner asks our relay for work, so it needs no public address and no open port. On a server with an open port, use --port and --ip instead. Starting writes an address to the chain. Escrow jobs use an agreed roster and need a linked test EVM address (associate-evm-key), so ask for a slot first.',
      'python neurons/miner.py --role translator --wallet MY_WALLET --hotkey MY_MINER --relay'],
    verify: ['Find your UID and address in the job record’s plan, then check the record against the chain. Your bond, disclosure and withdrawal transactions should be listed. A passing local rehearsal is not a live submission.',
      'python -m quench check-cert docs/jobs/redis_multi_v4.json --anchor'],
    guide: ['operators.md#translate-a-function', 'Translator guide']
  },
  breaker: {
    glance: {
      does: 'Searches for one input where the Rust candidate and the original C disagree.',
      earns: 'A kill inside the window pays you the translator’s bond. On a surviving job, breakers who caught the planted control split 20% of the fee. In emission rounds a break pays exactly what its translator loses, and each input length you prove first pays once.',
      risks: 'No bond. Gas only: about 0.0006 test TAO reserved per job.',
      needs: 'A registered UID on SN692 and spare CPU. No model, and with --relay no server and no open port. Escrow jobs need a linked test EVM address.'
    },
    intro: 'Breakers are the adversaries. Each job opens a window in which you run differential fuzzing against the translator’s module. One disagreeing input is a kill, and the escrow pays you the bond. A job can also hide a deliberately wrong control module. Catching it proves you actually searched and earns your share of the coverage pool.',
    req: [...BASE,
      ['Model', 'None'],
      ['Machine', 'CPU-bound. Budget: about 600 CPU-seconds per job across three breakers (20 rounds × 10 s × 3). More cores mean more search. Not a minimum.']],
    configure: INSTALL,
    rehearse: ['Replay a settled v4 job offline. It recompiles both sides, reruns the hidden tests and checks the settlement maths. Studio replays archived jobs in the browser too.',
      'python -m quench check-cert docs/jobs/redis_multi_v4.json'],
    join: ['Register a hotkey on testnet SN692 and start. With --relay the miner asks our relay for work, so it needs no public address and no open port. On a server with an open port, use --port and --ip instead. Starting writes an address to the chain. Escrow jobs need a linked test EVM address too.',
      'python neurons/miner.py --role breaker --wallet MY_WALLET --hotkey MY_MINER --relay'],
    verify: ['Look for your UID among the coverage recipients or in the kill, then check the record against the chain. Compare the payout with your withdrawal receipt.',
      'python -m quench check-cert docs/jobs/redis_multi_v4.json --anchor'],
    guide: ['operators.md#join-as-a-miner', 'Miner guide']
  },
  validator: {
    glance: {
      does: 'Rebuilds each accept, reject, kill and coverage decision from your own inputs and the chain, then signs one ballot.',
      earns: 'Nothing from the job fee. The escrow needs two votes per action. Validators are rewarded through normal subnet emissions.',
      risks: 'Gas only: about 0.006 test TAO reserved per job. Your key never leaves your machine.',
      needs: 'An active permitted validator UID on SN692, a linked test EVM address and Foundry for the rehearsal.'
    },
    intro: 'Validators never sign what the coordinator hands them. Your machine recomputes each ballot from your own copy of the source, examples and on-chain state, and refuses anything else. Votes travel through a private folder shared with the coordinator. Only proposals and signed transactions cross it. Your key, journal and inputs stay local.',
    req: [...BASE,
      ['Foundry', 'anvil and forge, plus forge-std in contracts/lib, for the local rehearsal'],
      ['Shared folder', 'One private, two-way synced folder per job with the coordinator. You choose the sync tool.'],
      ['Machine', 'Estimate: 2 vCPU / 4 GB. Each ballot compiles both sides and replays the hidden tests.']],
    configure: INSTALL + '\ngit clone --depth 1 https://github.com/foundry-rs/forge-std contracts/lib/forge-std',
    rehearse: ['Run a full two-voter job on a disposable local chain. It covers a separate signer process, a restart, a refused change of approvals, a timeout and an offline replay. Make sure the quorum test ran. A skip means Foundry is missing.',
      'python -m pytest -q tests/test_v4_mailbox.py -rs'],
    join: ['Start with the wallet-free preflight. Then agree the plan with a check-in through the shared folder, before anyone is funded. Signing is a separate opt-in command, run only after the job is posted. Full steps are in the separate-validator guide.',
      'python -m scripts.v4_operator JOB.c EXAMPLES.txt --roster ROSTER.json \\\n  --uid YOUR_UID --gas-budget-wei 25000000000000000\n# then, with the same arguments:  --directory SHARED_DIR --check-in'],
    verify: ['Check the record against the chain, then find both vote transactions for each action and confirm one of them is yours.',
      'python -m quench check-cert docs/jobs/redis_multi_v4.json --anchor'],
    guide: ['external-v4.md', 'Separate validator guide']
  }
};

let role, index, state, saved = true;
const key = r => 'quench.checklist.v1.' + r;
function store() {
  try { localStorage.setItem(key(role), JSON.stringify(state)); localStorage.setItem('quench.role', role); }
  catch { saved = false; }
  get('scope').textContent = saved ? 'Self-reported · saved on this device only' : 'Self-reported · this session only';
}

function render(i, focus = true) {
  index = i; state.step = i; store();
  const R = ROLES[role];
  const [body, cmd] = [
    [R.intro, ''],
    ['Supported environments and what you need. Hardware figures are estimates unless marked measured. Testnet only: you need test TAO, not real funds.', ''],
    ['From a fresh checkout. Keep wallets and provider keys on your own machine. This portal never asks for them.', R.configure],
    R.rehearse, R.join, R.verify
  ][i];
  get('position').textContent = `${role} · step 0${i + 1} of 06`;
  get('heading').textContent = STEPS[i];
  get('body').textContent = body;
  const table = get('req');
  table.hidden = i !== 1;
  table.replaceChildren(...R.req.map(([k, v]) => {
    const row = document.createElement('div');
    const dt = document.createElement('dt'), dd = document.createElement('dd');
    dt.textContent = k; dd.textContent = v; row.append(dt, dd); return row;
  }));
  get('snippet').hidden = !cmd;
  get('cmd').textContent = cmd;
  get('copy').textContent = 'Copy';
  const link = get('guide');
  const [href, label] = i === 3 && role === 'breaker' ? ['/studio', 'Open Studio →'] :
    i === 5 ? ['/', 'See recorded jobs on the dashboard →'] : [docs + R.guide[0], R.guide[1] + ' ↗'];
  link.href = href; link.textContent = label;
  [...get('list').children].forEach((b, n) => {
    const done = state.done[n];
    b.firstChild.textContent = done ? '✓' : '0' + (n + 1);
    b.firstChild.className = done ? 'done' : '';
    b.setAttribute('aria-label', STEPS[n] + (done ? ', marked complete' : ''));
    n === i ? b.setAttribute('aria-current', 'step') : b.removeAttribute('aria-current');
  });
  const count = state.done.filter(Boolean).length;
  get('count').textContent = `${count} / 6 marked`;
  document.querySelector('progress').value = count;
  get('mark').textContent = state.done[i] ? 'Unmark' : 'Mark complete';
  get('mark').setAttribute('aria-pressed', String(state.done[i]));
  get('prev').disabled = !i;
  get('next').disabled = i === 5;
  if (focus) get('heading').focus({ preventScroll: true });
}

function switchRole() {
  const hash = location.hash.slice(1);
  let last = null;
  try { last = localStorage.getItem('quench.role'); } catch {}
  role = Object.hasOwn(ROLES, hash) ? hash : Object.hasOwn(ROLES, last) ? last : 'translator';
  document.querySelectorAll('.roles a').forEach(a =>
    a.hash === '#' + role ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  const G = ROLES[role].glance;
  for (const k of ['does', 'earns', 'risks', 'needs']) get('g-' + k).textContent = G[k];
  state = { step: 0, done: Array(6).fill(false) };
  try {
    const s = JSON.parse(localStorage.getItem(key(role)));
    if (Number.isInteger(s?.step) && s.step >= 0 && s.step < 6 && Array.isArray(s.done) && s.done.length === 6)
      state = { step: s.step, done: s.done.map(Boolean) };
  } catch { saved = false; }
  get('resume').hidden = !(state.step || state.done.some(Boolean));
  get('resume').textContent = `Resumed ${role} at step 0${state.step + 1}.`;
  render(state.step, false);
}

STEPS.forEach((name, i) => {
  const b = document.createElement('button');
  b.type = 'button';
  b.append(document.createElement('code'), name);
  b.onclick = () => render(i);
  get('list').append(b);
});
get('prev').onclick = () => render(index - 1);
get('next').onclick = () => render(index + 1);
get('mark').onclick = () => { state.done[index] = !state.done[index]; render(index, false); };
get('copy').onclick = async () => {
  try { await navigator.clipboard.writeText(get('cmd').textContent); get('copy').textContent = 'Copied'; }
  catch { get('copy').textContent = 'Select the text to copy'; }
};

async function refresh() {
  get('reload').disabled = true;
  get('chain').textContent = 'Reading…';
  try {
    const res = await fetch('/api/summary', { cache: 'no-store', signal: AbortSignal.timeout(10000) });
    if (!res.ok) throw Error(res.status);
    const d = await res.json();
    const neurons = Array.isArray(d.neurons) ? d.neurons : [];
    const n = r => neurons.filter(x => x.role === r).length;
    const when = d.roster_updated ? new Date(d.roster_updated * 1000).toLocaleString() : null;
    get('chain').textContent = d.roster_live
      ? `${neurons.length} UIDs on SN692: ${n('translator')} translators, ${n('breaker')} breakers, ${n('validator')} validators. Read from chain ${when || 'recently'}. Registration is not activity.`
      : 'Chain unreachable, so this is the built-in snapshot of SN692, not a live read. Registered roles are unconfirmed.';
    const jobs = Array.isArray(d.customer_jobs) ? d.customer_jobs : [];
    get('records').textContent = jobs.length
      ? `${jobs.length} archived escrow jobs, ${jobs.filter(j => /v4/.test(j.title || '')).length} of them on v4. Quench ran every role in them.`
      : 'No archived jobs reported by this server.';
  } catch {
    get('chain').textContent = 'Status unavailable. Your checklist still works.';
    get('records').textContent = '—';
  } finally { get('reload').disabled = false; }
}
get('reload').onclick = refresh;
window.addEventListener('hashchange', switchRole);
switchRole();
refresh();
