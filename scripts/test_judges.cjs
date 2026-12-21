const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {compare} = require('../dashboard/judges.js');
const lines = fs.readFileSync(path.join(__dirname, '../docs/allocation-results.csv'), 'utf8').trimEnd().split('\n');
const fields = lines.shift().split(',');
const data = lines.map(line => {
  const items = line.split(',');
  assert.equal(items.length, fields.length);
  return Object.fromEntries(fields.map((key,i) => [key, items[i]]));
});
const defaults = {mode:'pooled', cohort:'evaluation', budget:2916, calls:4};
assert.match(compare(data, defaults).finding, /4 of 20 families for \$0.039953/);
assert.match(compare(data, {...defaults, mode:'fixed'}).note, /no attempts/);
assert.throws(() => compare([],defaults), /Incomplete/);
for (const mode of ['fixed','pooled'])
  for (const cohort of ['evaluation','all'])
    for (const calls of [1,2,4])
      for (const budget of [2916,5832,11664,25000]) {
        const view = compare(data, {mode,cohort,calls,budget});
        assert.equal(view.rows.length, 8);
        assert.doesNotMatch(view.finding+view.note, /NaN|undefined/);
      }
