const {compile, check, compare} = require('../dashboard/play/runner.js');
const assert = require('node:assert/strict');
for (const name of ['ns_parse','dns_parse','fnmatch-v3','dn_comp-q2','redis_crc16']) {
  const bundle = require('../dashboard/play/'+name+'.json');
  const mods = compile(bundle.modules);
  const result = check(bundle, mods);
  assert.equal(result[2].matches, false);
  assert.equal(result[1].matches, true);
  assert.throws(()=>compare(mods, 'fff', 10));
  assert.throws(()=>compare(mods, '00', 4097));
  assert.throws(()=>check(bundle,[mods[0],mods[1],mods[1]]));
  console.log(name, result.map(x=>x.rc), '400 cases + recorded kill passed');
}
