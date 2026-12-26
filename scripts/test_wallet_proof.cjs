const {check, bytes} = require('../dashboard/play/proof.js'), {modules} = require('../dashboard/play/wallet.json');
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path'), zlib = require('node:zlib');
const read = p => fs.readFileSync(path.join(__dirname, '..', p));
const proof = new Uint8Array(zlib.inflateSync(read('examples/trezor/keccak/proof.qp.z')));
const replay = async (c, rust, p) => check((await WebAssembly.instantiate(read('dashboard/play/prover.wasm'), {})).instance.exports, [bytes(c), bytes(rust), p]);
(async () => {
  const good = await replay(...modules, proof);
  assert.equal(good.result, 'valid');
  assert.equal(good.bytes, 200);
  for (const page of ['judges', 'playground'])  // the wall has a square for each stretch of these steps
    assert.match(read(`dashboard/${page}.html`).toString(), new RegExp(`id="wallet" data-steps="${good.lemmas}"`));
  for (const at of [100, proof.length >> 1, proof.length - 5]) {
    const bad = proof.slice();
    bad[at] ^= 1;
    assert.notEqual((await replay(...modules, bad)).result, 'valid');
  }
  assert.notEqual((await replay(modules[0], modules[0], proof)).result, 'valid');  // it is about these two programs only
})();
