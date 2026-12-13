// Fresh import-free WASM instances for each case. Main thread terminates stalled workers.
function run(module, hex, cap) {
  const {memory, in_ptr, out_ptr, run_case} = new WebAssembly.Instance(module, {}).exports;
  const input = Uint8Array.from(hex.match(/../g) || [], b => parseInt(b, 16));
  new Uint8Array(memory.buffer, in_ptr(), input.length).set(input);
  try {
    const rc = run_case(input.length, cap);
    const bytes = new Uint8Array(memory.buffer, out_ptr(), Math.max(0, Math.min(cap, rc)));
    return {rc, hex: Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')};
  } catch (err) {
    if (err instanceof WebAssembly.RuntimeError) return {trap:true};
    throw err;
  }
}
function compare(modules, hex, cap) {
  if (!/^(?:[a-f0-9]{2}){0,4096}$/i.test(hex) || !Number.isInteger(cap) || cap < 0 || cap > 4096)
    throw Error('Enter whole bytes in hex and a capacity from 0 to 4096.');
  const out = modules.map(m => run(m, hex, cap));
  if (out[0].trap) throw Error('C trapped. This input cannot count as a break.');
  return out.map(x => ({...x, matches:x.rc === out[0].rc && x.hex === out[0].hex}));
}
function compile(parts) {
  return parts.map(s => new WebAssembly.Module(Uint8Array.from(atob(s), c => c.charCodeAt(0))));
}
function check(bundle, modules) {
  const {tests, record} = bundle;
  if (tests.length !== 400 || !record.closed || record.bonds['1'].state !== 'Survived'
      || record.bonds['4'].state !== 'Killed') throw Error('Incomplete job record.');
  for (const [hex, cap] of tests)
    if (!compare(modules, hex, cap)[1].matches) throw Error('Survivor failed a test.');
  const k = record.bonds['4'].killed, out = compare(modules, k.hex, k.cap);
  if (!out[1].matches || out[2].matches) throw Error('Witness did not reproduce.');
  return out;
}
if (typeof module !== 'undefined') module.exports = {check, compile, compare};
else self.onmessage = ({data}) => {
  try {
    const mods = compile(data.bundle.modules);
    const out = data.verify ? check(data.bundle, mods) : compare(mods, data.hex, data.cap);
    self.postMessage({out});
  } catch (e) { self.postMessage({error:e.message}); }
};
