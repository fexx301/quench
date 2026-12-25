// Replays a proof with the Rust checker compiled to WebAssembly. Nothing is sent anywhere.
async function checker() {
  const {instance} = await WebAssembly.instantiate(await (await fetch('/play/prover.wasm')).arrayBuffer(), {});
  return instance.exports;
}
async function unpack(url) {
  const res = await fetch(url);
  if (!res.ok) throw Error('Proof unavailable.');
  return new Uint8Array(await new Response(res.body.pipeThrough(new DecompressionStream('deflate'))).arrayBuffer());
}
// Memory is not given back between calls, so each check gets a fresh instance.
function check(x, parts) {
  const args = parts.flatMap(p => {
    const at = x.alloc(p.length);
    new Uint8Array(x.memory.buffer, at, p.length).set(p);
    return [at, p.length];
  });
  const out = x.check_proof(...args);
  const n = new DataView(x.memory.buffer).getUint32(out, true);
  return JSON.parse(new TextDecoder().decode(new Uint8Array(x.memory.buffer, out + 4, n)));
}
const bytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
if (typeof module !== 'undefined') module.exports = {check, bytes};
else self.onmessage = async ({data}) => {
  try {
    const proof = await unpack(data.url);
    if (data.damage) proof[80 + Math.floor(Math.random() * (proof.length - 80))] ^= 1 << Math.floor(Math.random() * 8);
    const x = await checker(), start = performance.now();
    self.postMessage({...check(x, [bytes(data.c), bytes(data.rust), proof]), ms: performance.now() - start, size: proof.length});
  } catch (e) { self.postMessage({result: 'error', why: e.message}); }
};
