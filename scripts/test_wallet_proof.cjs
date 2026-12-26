const {check, bytes} = require('../dashboard/play/proof.js'), {PROOFS} = require('../dashboard/play/wall.js');
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path'), zlib = require('node:zlib');
const read = p => fs.readFileSync(path.join(__dirname, '..', p));
const replay = async (c, rust, p) => check((await WebAssembly.instantiate(read('dashboard/play/prover.wasm'), {})).instance.exports, [bytes(c), bytes(rust), p]);
(async () => {
  for (const [name, {steps}] of Object.entries(PROOFS)) {
    const {modules} = require(`../dashboard/play/${name}.json`);
    const proof = new Uint8Array(zlib.inflateSync(read(`examples/trezor/${name}/proof.qp.z`)));
    const good = await replay(...modules, proof);
    assert.equal(good.result, 'valid');
    assert.equal(good.lemmas, steps);  // what the page says and draws
    for (const at of [100, proof.length >> 1, proof.length - 5]) {
      const bad = proof.slice();
      bad[at] ^= 1;
      assert.notEqual((await replay(...modules, bad)).result, 'valid');
    }
    assert.notEqual((await replay(modules[0], modules[0], proof)).result, 'valid');  // it is about these two programs only
    for (const page of ['judges', 'playground']) assert.ok(read(`dashboard/${page}.html`).includes(`data-proof="${name}"`));
  }
})();
