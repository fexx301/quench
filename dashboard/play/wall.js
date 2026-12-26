'use strict';
// A proof, checked on the visitor's own device and shown as a wall. Each square is a stretch of its steps, lit as far as the checker got.
const PROOFS = {
  blake2b: {steps: 4779, inputs: '10⁵³⁹', text: 'Every Bittensor block and address goes through this function. Its C is in Trezor\'s hardware wallets. We wrote it again in safe Rust, and this is the proof that both always do the same.',
    c: '*(a) = *(a) + *(b) + m[…];\n*(d) = rotr64(*(d) ^ *(a), 32);', rust: 'v[a] = v[a].wrapping_add(v[b]) …;\nv[d] = (v[d] ^ v[a]).rotate_right(32);'},
  sha256: {steps: 36418, inputs: '10²³¹', text: 'Bitcoin\'s miners do little else than run this function. Its C is in Trezor\'s hardware wallets. We wrote it again in safe Rust, and this is the proof that both always do the same.',
    c: 'T1 = h + Sigma1_256(e) + …;\nT2 = Sigma0_256(a) + Maj(a, b, c);', rust: 'let t1 = h.wrapping_add(sum1) …;\nlet t2 = sum0.wrapping_add(…);'},
  keccak: {steps: 191178, inputs: '10⁴⁸¹', text: 'Every Ethereum address comes out of this function. Its C is in Trezor\'s hardware wallets. We wrote it again in safe Rust, and this is the proof that both always do the same.',
    c: 'A[0 + i] ^= ~A1 & A[2 + i];\nA[1 + i] ^= ~A[2 + i] & A[3 + i];', rust: 'a[row + x] = b[row + x]\n  ^ (!b[row + (x + 1) % 5] & …'},
};
if (typeof module !== 'undefined') module.exports = {PROOFS};
else (() => {
  const root = document.getElementById('wallet');
  if (!root) return;
  const part = name => root.querySelector(`[data-${name}]`);
  const canvas = part('wall'), verdict = part('verdict'), detail = part('detail'), buttons = root.querySelectorAll('button');
  const SQUARES = 996, SIZE = 6, GAP = 3;
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const packed = {}, programs = {};
  let name = 'blake2b', frame, view = {lit: 0, broken: -1, scan: -1};

  function draw() {
    const width = canvas.clientWidth, scale = devicePixelRatio || 1, style = getComputedStyle(root);
    const columns = Math.max(1, Math.floor((width + GAP) / (SIZE + GAP))), height = Math.ceil(SQUARES / columns) * (SIZE + GAP) - GAP;
    canvas.width = width * scale;
    canvas.height = height * scale;
    canvas.style.height = height + 'px';
    const c = canvas.getContext('2d'), colour = name => style.getPropertyValue(name).trim();
    const [on, off, bad] = ['--steel', '--ink-3', '--ember'].map(colour);
    c.scale(scale, scale);
    for (let i = 0; i < SQUARES; i++) {
      const lit = i < view.lit, wrong = i === view.broken, near = view.scan < 0 ? 0 : Math.max(0, 1 - Math.abs(i / SQUARES - view.scan) * 7);
      c.fillStyle = wrong || (view.broken >= 0 && i > view.broken) ? bad : lit || near ? on : off;
      c.globalAlpha = wrong ? 1 : lit ? .55 + .45 * ((i * 7919 % 97) / 97) : view.broken >= 0 && i > view.broken ? .16 : .15 + .5 * near;
      const grow = wrong ? 3 : 0;
      c.fillRect(i % columns * (SIZE + GAP) - grow, Math.floor(i / columns) * (SIZE + GAP) - grow, SIZE + 2 * grow, SIZE + 2 * grow);
    }
  }
  function animate(milliseconds, step) {
    cancelAnimationFrame(frame);
    return new Promise(done => {
      const begin = performance.now();
      const tick = now => {
        const t = still ? 1 : Math.min(1, (now - begin) / milliseconds);
        step(t);
        draw();
        if (t < 1) frame = requestAnimationFrame(tick);
        else done();
      };
      frame = requestAnimationFrame(tick);
    });
  }
  const say = (kind, title, text) => { root.dataset.state = kind; verdict.innerHTML = title; detail.textContent = text; };
  const number = n => n.toLocaleString('en');

  function ask(message) {
    return new Promise((answer, fail) => {
      const worker = new Worker('/play/proof.js');
      const late = setTimeout(() => { worker.terminate(); fail(Error('this took over a minute here')); }, 60000);
      const end = f => value => { clearTimeout(late); worker.terminate(); f(value); };
      worker.onerror = end(() => fail(Error('this browser cannot run the checker')));
      worker.onmessage = end(({data}) => answer(data));
      worker.postMessage(message);
    });
  }
  async function check(damage) {
    buttons.forEach(b => b.disabled = true);
    say('busy', damage ? 'One bit changed. <em>Does it notice?</em>' : 'Checking <em>every step…</em>', 'On your device. No server takes part in the verdict.');
    view = {lit: 0, broken: -1, scan: 0};
    let busy = true;
    const scan = async () => { while (busy) { await animate(900, t => { view.scan = t; }); if (still) break; } };
    scan();
    try {
      const [c, rust] = (await load(name)).modules, {steps, inputs} = PROOFS[name];
      packed[name] ??= await fetch(`/play/${name}.qp.z`).then(r => { if (!r.ok) throw Error('the proof did not load'); return r.arrayBuffer(); });
      const [data] = await Promise.all([ask({c, rust, packed: packed[name], damage}), new Promise(r => setTimeout(r, still ? 0 : 700))]);
      busy = false;
      const step = data.result === 'valid' ? steps : Number(/step (\d+)/.exec(data.why)?.[1] ?? 0), upto = Math.min(SQUARES, Math.ceil(step / steps * SQUARES));
      view = {lit: 0, broken: -1, scan: -1};
      await animate(850, t => { view.lit = Math.round(upto * (1 - (1 - t) ** 3)); });
      if (data.result === 'valid') {
        say('good', 'Right for <em>every</em> input.', `${number(data.lemmas)} steps replayed on this device in ${number(Math.max(1, Math.round(data.ms)))} ms. That covers about ${inputs} inputs, more than anyone could ever test.`);
      } else {
        view = {lit: Math.max(0, upto - 1), broken: Math.max(0, upto - 1), scan: -1};
        draw();
        say('bad', `Refused at step <em>${number(step)}.</em>`, damage ? 'One changed bit was enough. Every step has to follow from the ones before it, and this one no longer does.' : `The checker says: ${data.why}.`);
      }
    } catch (e) {
      busy = false;
      view.scan = -1;
      cancelAnimationFrame(frame);
      draw();
      say('bad', 'No answer.', `Sorry, ${e.message}. Try again, or run the same check from the command line.`);
    }
    buttons.forEach(b => b.disabled = false);
  }
  const load = which => programs[which] ??= fetch(`/play/${which}.json`).then(r => { if (!r.ok) throw Error('the programs did not load'); return r.json(); })
    .catch(e => { delete programs[which]; throw e; });  // so that the next press tries again
  function show(which) {
    name = which;
    root.querySelectorAll('[data-proof]').forEach(b => b.setAttribute('aria-pressed', b.dataset.proof === which));
    const {text, c, rust} = PROOFS[which];
    cancelAnimationFrame(frame);
    view = {lit: 0, broken: -1, scan: -1};
    say('ready', 'Right for <em>every</em> input?', text);
    part('c-line').textContent = c;
    part('rust-line').textContent = rust;
    draw();
    load(which).then(p => { if (name === which) { part('c').textContent = p.sources[0]; part('rust').textContent = p.sources[1]; } }).catch(() => {});
  }
  root.querySelectorAll('[data-proof]').forEach(b => { b.onclick = () => show(b.dataset.proof); });
  show(name);
  part('check').onclick = () => check(false);
  part('damage').onclick = () => check(true);
  new ResizeObserver(draw).observe(canvas);
  matchMedia('(prefers-color-scheme: light)').addEventListener('change', draw);
  addEventListener('themechange', draw);
  document.fonts?.ready.then(draw);
})();
