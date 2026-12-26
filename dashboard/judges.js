'use strict';
const labels = {
  qwen_first: 'Qwen · first reply',
  deepseek_first: 'DeepSeek · first reply',
  qwen_repair: 'Qwen + repair',
  deepseek_repair: 'DeepSeek + repair',
  qwen_then_deepseek: 'Qwen → DeepSeek',
  deepseek_then_qwen: 'DeepSeek → Qwen',
  central_pair: 'Centralized pair',
  miner_pair: 'Miner pair'
};
const usd = micro => '$' + (Number(micro) / 1e6).toFixed(6);

function compare(data, {mode, cohort, budget, calls}) {
  const rows = data.filter(r => r.mode === mode && r.cohort === cohort &&
    Number(r.ceiling) === Number(budget) && Number(r.max_calls) === Number(calls));
  const byPolicy = new Map(rows.map(row => [row.policy, row]));
  if (rows.length !== 8 || Object.keys(labels).some(key => !byPolicy.has(key))) {
    throw Error('Incomplete comparison');
  }
  const n = Number(rows[0].families);
  const best = Math.max(...rows.map(r => Number(r.passed)));
  const winners = rows.filter(r => Number(r.passed) === best);
  const cheapest = winners.reduce((a,b) => Number(a.accounted) <= Number(b.accounted) ? a : b);
  const pair = byPolicy.get('miner_pair');
  const finding = best
    ? `${labels[cheapest.policy]} passed ${best} of ${n} families for ${usd(cheapest.accounted)} in accounted costs. ` +
      (winners.length === 1 ? 'It had the most passes.' : 'It cost the least among the strategies tied for most passes.')
    : 'No strategy passed a family within these limits.';
  const note = Number(pair.attempted) === 0
    ? 'The parallel pairs could not reserve both first calls within these limits. They made no attempts.'
    : `The miner pair and centralized pair both passed ${pair.passed} of ${n}. Each attempted ${pair.attempted} families.`;
  return {rows, finding, note: `Total allowance ${usd(n * budget)}. ${note}`};
}

async function start() {
  const el = id => document.getElementById(id);
  const table = el('results');
  const controls = ['budget','mode','cohort','calls'].map(el);
  function render(data) {
    const selected = Object.fromEntries(controls.map(item => [item.id, item.value]));
    const view = compare(data, selected);
    table.tBodies[0].replaceChildren();
    for (const r of view.rows) {
      const tr = table.tBodies[0].insertRow();
      if (r.policy === 'miner_pair') tr.dataset.pair = '';
      tr.insertCell().textContent = labels[r.policy];
      const score = tr.insertCell();
      score.dataset.label = 'Passed';
      const mark = document.createElement('span');
      mark.className = 'mark';
      const track = document.createElement('span');
      track.className = 'track';
      const fill = document.createElement('i');
      fill.style.width = (100 * r.passed / r.families) + '%';
      track.append(fill);
      mark.append(track, r.passed + '/' + r.families);
      score.append(mark);
      for (const [name,value] of [['Calls',r.requests],['Reported',usd(r.reported)],['Accounted',usd(r.accounted)]]) {
        const cell = tr.insertCell();
        cell.dataset.label = name;
        cell.textContent = value;
      }
      tr.insertCell().textContent = r.passed_families.split(' ').join(', ') || '—';
    }
    el('finding').textContent = view.finding;
    el('notes').textContent = view.note;
    table.hidden = false;
  }
  // Links from other pages and the tour point at studies that start folded.
  function unfold() {
    const target = document.getElementById(location.hash.slice(1));
    if (target?.tagName === 'DETAILS') { target.open = true; target.scrollIntoView(); }
  }
  addEventListener('hashchange', unfold);
  unfold();
  fetch('/api/summary').then(response => response.json()).then(data => {
    const last = data.rounds[0];
    if (!last || !data.production) throw Error('No data');
    const stamp = new Date(last.time * 1000).toISOString().slice(0,16).replace('T',' ');
    const gap = data.production.rounds_without_acceptance;
    el('health').textContent = `Validator A · block ${last.block} · ${stamp} UTC · ` +
      (gap ? `last accepted translation ${gap} ${gap === 1 ? 'round' : 'rounds'} ago` : 'latest round accepted a translation');
  }).catch(() => { el('health').textContent = 'Validator status unavailable. Archived evidence remains accessible.'; });
  try {
    const response = await fetch('/api/allocation');
    if (!response.ok) throw Error('No data');
    const data = await response.json();
    render(data);
    controls.forEach(control => control.addEventListener('change', () => render(data)));
  } catch {
    controls.forEach(control => { control.disabled = true; });
    el('finding').textContent = 'Comparison unavailable. Download the results below to review the recorded data.';
  }
}
if (typeof document !== 'undefined') start();
if (typeof module !== 'undefined') module.exports = {compare};
fetch('/play/proofs.json').then(r => r.json()).then(rows => {
  const names = {redis_crc16: 'Redis crc16', 'dn_comp-q2': 'musl dn_comp', ns_parse: 'musl ns_parse', dns_parse: 'musl dns_parse',
    'fnmatch-v3': 'musl fnmatch', picohttpparser_chunked_v4_run3: 'picohttpparser chunked decoder'};
  const shown = ['redis_crc16', 'dns_parse', 'ns_parse', 'dn_comp-q2', 'fnmatch-v3'];
  const body = document.querySelector('#ladder tbody');
  for (const r of rows.sort((a, b) => b.bytes - a.bytes)) {
    const row = body.insertRow();
    for (const text of [names[r.name] || r.name, `${r.bytes} bytes`, r.lemmas.toLocaleString('en')]) row.insertCell().textContent = text;
    const cell = row.insertCell();
    if (shown.includes(r.name)) {
      const a = document.createElement('a');
      a.href = '/playground?job=' + r.name; a.textContent = 'Check it →';
      cell.append(a);
    }
  }
  document.querySelector('#ladder').hidden = false;
}).catch(() => {});
