'use strict';
const el = id => document.getElementById(id);
function navigate() {
  const page = ['economics','pilot'].includes(location.hash.slice(1)) ? location.hash.slice(1) : 'review';
  for (const section of document.querySelectorAll('main section')) section.hidden = section.id !== page;
  for (const a of document.querySelectorAll('nav a')) {
    if (a.hash === '#' + page) a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  }
  window.scrollTo(0,0);
}
window.addEventListener('hashchange', navigate);
navigate();

function download(name, data, type='text/plain') {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([data], {type}));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}
async function digest(bytes) {
  const hash = await crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2,'0')).join('');
}
let worker, timer, revision = 0;
function stop() {
  clearTimeout(timer);
  worker?.terminate();
  el('run').disabled = false;
}
function replay(bundle) {
  stop();
  el('run').disabled = true;
  el('replay').textContent = 'Replaying in this browser…';
  function done(ok) {
    stop();
    el('replay').textContent = ok
      ? 'Local replay passed. Rust matched C on all 400 cases and the separate control behaved differently as recorded.'
      : 'Replay could not confirm this record. Retry or use the CLI to check the archive.';
  }
  try {
    worker = new Worker('/play/runner.js');
    worker.onmessage = e => done(Boolean(e.data.out));
    worker.onerror = () => done(false);
    timer = setTimeout(() => done(false), 15000);
    worker.postMessage({bundle,verify:true});
  } catch { done(false); }
}
function stats(rows) {
  return rows.map(([label,value]) => '<div><dt>'+label+'</dt><dd>'+value+'</dd></div>').join('');
}
async function review(button) {
  const id = button.dataset.job, token = ++revision;
  stop();
  for (const b of document.querySelectorAll('[data-job]')) b.setAttribute('aria-pressed', b === button);
  el('result').hidden = true;
  el('status').textContent = 'Loading archive…';
  el('replay').textContent = '';
  el('result').querySelectorAll('details').forEach(d => d.open = false);
  try {
    const [raw,play] = await Promise.all([fetch('/records/'+id+'.json'),fetch('/play/'+id+'.json')]);
    if (!raw.ok || !play.ok) throw Error();
    const bytes = await raw.arrayBuffer(), bundle = await play.json();
    const job = JSON.parse(new TextDecoder().decode(bytes));
    const uid = job.audited.survivors[0], rust = job.translations[uid];
    if (!job.closed || job.bonds[uid].state !== 'Survived' || bundle.tests.length !== 400 ||
        await digest(bytes) !== bundle.digest ||
        await digest(new TextEncoder().encode(rust)) !== job.bonds[uid].rust_sha256) throw Error();
    if (token !== revision) return;
    const name = button.firstChild.textContent;
    el('status').textContent = name+' · Escrow v3 · Testnet job '+job.job;
    el('stats').innerHTML = stats([['Recorded cases',400],['Job rounds',Number(job.break_rounds)],['Verdict','Survived']]);
    el('source').textContent = job.c_src;
    el('rust').textContent = rust;
    el('compare').href = '/playground?job='+id;
    el('run').onclick = () => replay({...bundle,record:job});
    el('cert').onclick = () => download(id+'.json',bytes,'application/json');
    el('rs').onclick = () => download(id+'.rs',rust);
    el('report').onclick = () => download(id+'-report.md',[
      '# Quench migration review · musl / '+name, '',
      'Recorded Quench-operated testnet trial. The upstream project did not commission this job.',
      'Escrow v3 '+job.escrow+' · Job '+job.job+' · Revision '+job.code,
      'Survivor UID '+uid+' · '+bundle.tests.length+' recorded cases · '+job.break_rounds+' job rounds.',
      'The Rust candidate survived the recorded evaluation. Untested inputs may differ.',
      'Browser replay status at export — '+(el('replay').textContent || 'No local replay requested.'),
      '', 'Rust SHA-256 — '+job.bonds[uid].rust_sha256, 'Certificate SHA-256 — '+bundle.digest,
      '', 'After repository setup, run `python -m quench check-cert '+id+'.json` from the certificate directory.',
      'Add `--anchor` for a network check with Foundry installed.',
      'https://github.com/fexx301/quench/blob/'+job.code+'/README.md',''
    ].join('\n'),'text/markdown');
    el('result').hidden = false;
  } catch {
    if (token === revision) el('status').textContent = 'Could not verify the archive. Use HTTPS or localhost and select the example to retry.';
  }
}
for (const button of document.querySelectorAll('[data-job]')) button.onclick = () => review(button);
review(document.querySelector('[data-job]'));

async function rehearsal(path='', target) {
  const options = target && {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({target})};
  const response = await fetch('/api/rehearsal'+path, options);
  const body = await response.json();
  if (!response.ok) throw Error(body.error);
  return body;
}
const STAGES = {gate:'Compiles with unsafe forbidden',tests:'New hidden tests',attack:'Breaker attack',audit:'Final audit'};
function node(tag, text, props={}) {
  const item = Object.assign(document.createElement(tag), props);
  item.append(...[text].flat());
  return item;
}
function readable(hex, length) {
  const bytes = hex.match(/../g) || [];
  if (!bytes.length) return 'No bytes at all';
  const codes = bytes.map(b => parseInt(b,16));
  const text = codes.every(c => c === 0 || (c > 31 && c < 127))
    ? codes.map(c => c ? String.fromCharCode(c) : '␀').join('') : bytes.join(' ');
  return text+(length > bytes.length ? ' … '+length+' bytes in all' : '');
}
// Everything on a card comes from the run's own events. Nothing here decides who won.
function contestant(name, events, report) {
  const marks = {}, broken = events.find(e => e.passed === false), last = events.at(-1);
  for (const e of events) marks[e.stage] = e.passed === null ? 'wait' : e.passed ? 'pass' : 'fail';
  const state = broken ? 'broken' : marks.audit === 'pass' ? 'survived' : marks.attack === 'wait' ? 'attack' : last ? 'checking' : 'waiting';
  const verdict = {broken:'Broken',survived:'Survived',attack:'Under attack',checking:'Checking',waiting:'Waiting'}[state];
  const card = node('section', [node('h3','Submission '+name), node('div',verdict,{className:'verdict'})], {className:'sub'});
  card.dataset.state = state;
  card.append(node('ul', Object.entries(STAGES).map(([stage,label]) => {
    const item = node('li', [node('b',{pass:'✓',fail:'✕',wait:'…'}[marks[stage]] || '·',{ariaHidden:'true'}), label]);
    if (marks[stage]) item.dataset.mark = marks[stage];
    if (marks[stage] === 'pass' || marks[stage] === 'fail') item.append(node('span',marks[stage] === 'pass' ? ' passed' : ' failed',{className:'sr'}));
    return item;
  })));
  if (broken?.witness) {
    const w = broken.witness;
    card.append(node('dl', [['Input that broke it',readable(w.hex,w.bytes)],['The C',w.c],['This Rust',w.rust]]
      .map(([label,value]) => node('div',[node('dt',label),node('dd',value)]))));
  }
  if (report) card.append(node('p', report.submissions[name].sabotaged_by_quench
    ? 'Quench planted a bug in this one.' : 'This was the honest translation.', {className:'told'}));
  return card;
}
let drawn = '';
function showRehearsal(run, count) {
  const events = run.events.slice(0,count), finished = run.state === 'done' && count >= run.events.length;
  const report = finished && run.result.report;
  // Redraw only on a change, so an animation is not restarted by every poll.
  if (drawn !== run.id+count+finished) {
    drawn = run.id+count+finished;
    ['A','B'].forEach((name,i) => {
      const card = contestant(name, events.filter(e => e.sub === name), report), old = el('duel').children[i];
      if (!old) el('duel').append(card);
      else if (old.dataset.state !== card.dataset.state) old.replaceWith(card);
      else old.replaceChildren(...card.childNodes);
    });
    el('duel').hidden = false;
  }
  el('live-log').replaceChildren(...events.map(e => node('li', e.at.toFixed(1)+' s · '+e.step+' · '+e.detail)));
  el('live-details').hidden = false;
  if (!finished) {
    const latest = events.at(-1);
    if (latest) el('live-status').textContent = latest.step+' · '+latest.detail;
    return;
  }
  const {zip} = run.result, name = 'quench-'+report.target;
  const bad = Object.keys(report.submissions).find(k => report.submissions[k].sabotaged_by_quench);
  el('live-status').textContent = report.missed_sabotage.length
    ? 'This run missed the bug planted in submission '+bad+'. A longer attack is needed.'
    : 'Finished in '+Number(report.seconds)+' seconds. The planted bug in submission '+bad+' was caught.';
  el('live-stats').innerHTML = stats([['Run',run.id.slice(0,8)],['New hidden cases',Number(report.cases)],
    ['Model cost','$0'],['Settlement','None']]);
  el('live-zip').hidden = !zip;
  el('live-zip').onclick = () => download(name+'.zip',Uint8Array.from(atob(zip),c => c.charCodeAt(0)),'application/zip');
  el('live-report').onclick = () => download(name+'-rehearsal.json',JSON.stringify(report,null,2),'application/json');
  el('live-record').hidden = report.target === 'redis_crc16'; // its record is not served here
  el('live-record').href = '/records/'+report.archived_settlement.record;
  el('live-record').download = report.archived_settlement.record;
  el('live-result').hidden = false;
}
el('rehearse').onsubmit = async e => {
  e.preventDefault();
  const button = e.target.querySelector('button');
  // Several steps can finish between two polls. Show them one by one. The log keeps the real times.
  const pace = matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 450;
  const wait = ms => new Promise(done => setTimeout(done,ms));
  button.disabled = true;
  el('live-result').hidden = el('live-details').hidden = el('duel').hidden = true;
  el('duel').replaceChildren();
  el('live-status').textContent = 'Starting…';
  try {
    const {id} = await rehearsal('', e.target.target.value);
    el('live-status').textContent = 'Starting run '+id.slice(0,8)+'…';
    for (let run, shown = 0;;) {
      if (!run || (run.state === 'running' && shown >= run.events.length)) run = await rehearsal('/'+id);
      shown = pace ? Math.min(shown+1,run.events.length) : run.events.length;
      showRehearsal(run,shown);
      if (shown >= run.events.length) {
        if (run.state === 'failed') throw Error('This run stopped before a result. Start a new one.');
        if (run.state === 'done') break;
      }
      await wait(pace || 500);
    }
  } catch (error) {
    el('live-status').textContent = error.message || 'The server did not answer. Try again.';
  }
  button.disabled = false;
};
rehearsal().then(({targets}) => {
  el('rehearse').target.replaceChildren(...targets.map(name => new Option(name)));
  el('live').hidden = !targets.length;
}).catch(() => {});

const money = new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
function calculate() {
  const form = el('model');
  if (!form.checkValidity()) {
    el('output').textContent = 'Complete the fields within their allowed ranges.';
    return;
  }
  const x = scenario(Object.fromEntries([...new FormData(form)].map(([k,v])=>[k,Number(v)])));
  const usd = n => money.format(n);
  el('output').innerHTML = '<dl>'+stats([['Customer fees',usd(x.gross)],['Combined margin',usd(x.combinedNet)]])+'</dl>'+
    '<div class="bar" aria-hidden="true"><i style="width:70%"></i><i style="width:20%"></i><i style="width:10%"></i></div>'+
    '<div id="split">70% translation '+usd(x.gross*.7)+'<br>20% coverage '+usd(x.gross*.2)+'<br>10% staking '+usd(x.gross*.1)+'</div>'+
    '<dl>'+stats([['Per translator',usd(x.translatorNet)],['Per breaker',usd(x.breakerNet)]])+'</dl>'+
    '<h3>Break-even · jobs per month</h3><dl>'+stats([['Translator',x.translatorFloor],['Breaker',x.breakerFloor],['Combined',x.combinedFloor ?? 'Unreachable']])+'</dl>'+
    '<p>At these rates, both roles cover their average costs from '+Math.max(x.translatorFloor,x.breakerFloor)+' jobs per month before extra costs. A positive combined margin can still leave one role short.</p>';
}
el('model').oninput = calculate;
el('model').onreset = () => setTimeout(calculate,0);
el('model').onsubmit = e => e.preventDefault();
calculate();

el('apply').oninput = () => { el('preview').hidden = true; };
el('apply').onsubmit = e => {
  e.preventDefault();
  const {project,url,fn,goal} = Object.fromEntries(new FormData(e.target));
  const body = ['Quench design partner request','',project.trim(),url.trim(),'Function — '+fn,'',goal.trim(),
    '', 'I confirm this is public material I can share. Please discuss scope before running a trial.'].join('\n');
  el('draft').textContent = body;
  el('issue').href = 'https://github.com/fexx301/quench/issues/new?'+new URLSearchParams({title:'Pilot request · '+fn,body});
  el('save').onclick = () => download('quench-pilot.txt',body);
  el('preview').hidden = false;
  el('preview').scrollIntoView({block:'nearest'});
};
