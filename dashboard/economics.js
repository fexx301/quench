'use strict';
// Costs and v4 allocations from docs/fee-market.md, perfect-translator scenario.
function scenario({tier, jobs, translators, breakers, host, extra}) {
  const rounds = {5:20, 20:60, 50:180}[tier];
  const gross = jobs * tier;
  const translation = tier * .7 - .0005;
  const coverage = tier * .2 - .0033 * rounds / 20;
  const combined = translation + coverage - extra;
  const fixed = host * (translators + breakers);
  const threshold = (cost, contribution) => contribution > 0 ? Math.ceil(cost / contribution) : null;
  return {
    gross, rounds,
    translatorNet: jobs * translation / translators - host,
    breakerNet: jobs * coverage / breakers - host,
    translatorFloor: threshold(host * translators, translation),
    breakerFloor: threshold(host * breakers, coverage),
    combinedFloor: threshold(fixed, combined),
    combinedNet: jobs * combined - fixed,
  };
}
if (typeof module !== 'undefined') module.exports = scenario;
