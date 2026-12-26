'use strict';
// A proof, checked on the visitor's own device and shown as a wall. Each square is a stretch of its steps, lit as far as the checker got.
(() => {
  const root = document.getElementById('wallet');
  if (!root) return;
  const part = name => root.querySelector(`[data-${name}]`);
  const canvas = part('wall'), verdict = part('verdict'), detail = part('detail'), buttons = root.querySelectorAll('button');
  const STEPS = Number(root.dataset.steps), EACH = 192, SQUARES = Math.ceil(STEPS / EACH), SIZE = 6, GAP = 3;
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let packed, frame, view = {lit: 0, broken: -1, scan: -1};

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
      const [c, rust] = (await programs).modules;
      packed ??= await fetch('/play/wallet.qp.z').then(r => { if (!r.ok) throw Error('the proof did not load'); return r.arrayBuffer(); });
      const [data] = await Promise.all([ask({c, rust, packed, damage}), new Promise(r => setTimeout(r, still ? 0 : 700))]);
      busy = false;
      const step = data.result === 'valid' ? STEPS : Number(/step (\d+)/.exec(data.why)?.[1] ?? 0), upto = Math.min(SQUARES, Math.ceil(step / EACH));
      view = {lit: 0, broken: -1, scan: -1};
      await animate(850, t => { view.lit = Math.round(upto * (1 - (1 - t) ** 3)); });
      if (data.result === 'valid') {
        say('good', 'Right for <em>every</em> input.', `${number(data.lemmas)} steps replayed on this device in ${number(Math.max(1, Math.round(data.ms)))} ms. That covers about 10⁴⁸¹ inputs, more than anyone could ever test.`);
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
      say('bad', 'No answer.', `Sorry, ${e.message}. The same check runs from the command line.`);
    }
    buttons.forEach(b => b.disabled = false);
  }
  const programs = fetch('/play/wallet.json').then(r => r.json());
  programs.then(p => { part('c').textContent = p.sources[0]; part('rust').textContent = p.sources[1]; }).catch(() => {});
  part('check').onclick = () => check(false);
  part('damage').onclick = () => check(true);
  new ResizeObserver(draw).observe(canvas);
  matchMedia('(prefers-color-scheme: light)').addEventListener('change', draw);
  addEventListener('themechange', draw);
  document.fonts?.ready.then(draw);
})();
