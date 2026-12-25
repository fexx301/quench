// The browser's proof check, on every published proof: accept it, refuse it damaged, and refuse it for another program.
const assert = require('node:assert/strict'), fs = require('node:fs'), zlib = require('node:zlib');
const {check, bytes} = require('../dashboard/play/proof.js');
const wasm = new WebAssembly.Module(fs.readFileSync(__dirname + '/../dashboard/play/prover.wasm'));
const run = parts => check(new WebAssembly.Instance(wasm, {}).exports, parts);
for (const {name, bytes: length, lemmas} of require('../docs/proofs/index.json')) {
  const play = __dirname + '/../dashboard/play/' + name + '.json';
  if (!fs.existsSync(play)) continue; // the playground shows five of them
  const [c, good, bad] = JSON.parse(fs.readFileSync(play)).modules.map(bytes);
  const proof = zlib.inflateSync(fs.readFileSync(`${__dirname}/../docs/proofs/${name}/proof.qp.z`));
  const start = performance.now(), got = run([c, good, proof]), ms = performance.now() - start;
  assert.deepEqual([got.result, got.bytes, got.lemmas], ['valid', length, lemmas]);
  assert.match(run([c, bad, proof]).why, /different programs/);
  for (const at of [90, proof.length >> 1, proof.length - 3]) {
    const damaged = Uint8Array.from(proof);
    damaged[at] ^= 16;
    assert.equal(run([c, good, damaged]).result, 'error', `${name}: byte ${at}`);
  }
  console.log(name, `${length} bytes, ${lemmas} steps, ${ms.toFixed(0)} ms, damage refused`);
}
