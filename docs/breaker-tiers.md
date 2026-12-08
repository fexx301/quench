# Breaker tiers against held-out backdoors

Each backdoor is confirmed with a trigger input before it counts. Plain and dictionary fuzzing get 10 s each. Measured on the 9 original families (before the 7 whole programs were added).

## held-out set 1

| shape | planted | plain | dictionary | symbolic (source) | symbolic time, mean |
|---|---|---|---|---|---|
| byte sum of first 8 == S | 9 | 9/9 | 9/9 | 0/9 | 0.00 s |
| two bytes 5 apart | 9 | 0/9 | 1/9 | 9/9 | 0.01 s |
| exact length + last byte | 9 | 1/9 | 2/9 | 9/9 | 0.01 s |
| 20-bit FNV of 6-byte prefix | 9 | 0/9 | 1/9 | 0/9 | 0.01 s |
| arithmetic: b1*7 + b3 == V | 9 | 9/9 | 9/9 | 9/9 | 0.02 s |
| **all** | 45 | 19/45 | 22/45 | 27/45 | |

## held-out set 2

| shape | planted | plain | dictionary | symbolic (source) | symbolic time, mean |
|---|---|---|---|---|---|
| xor of two bytes | 9 | 9/9 | 9/9 | 9/9 | 0.01 s |
| sum of two bytes | 9 | 9/9 | 9/9 | 9/9 | 0.01 s |
| big-endian u16 | 9 | 3/9 | 9/9 | 9/9 | 0.01 s |
| count of a byte value | 9 | 9/9 | 9/9 | 0/9 | 0.00 s |
| long input ending in E | 9 | 9/9 | 9/9 | 9/9 | 0.01 s |
| **all** | 45 | 39/45 | 45/45 | 36/45 | |

## Reading this

* **The tiers complement each other.** Fuzzing misses guards that pin bytes far apart or an exact
  length, and the source-level symbolic tier solves those in about 10 ms. The symbolic tier skips
  conditions it can't model (iterators such as `fold` and `filter().count()`), and fuzzing catches
  those. Combined: **37/45** on set 1 and **45/45** on set 2. The live breaker miner runs the symbolic
  tier first, then dictionary fuzzing.
* **Still open:** the hashed trigger (a 20-bit FNV of a prefix) escapes every tier (1/9). Catching it
  needs loop-aware symbolic execution or hash inversion; breakers who build that earn the canary and
  bond pay others miss.
* **Caveats.** Set 2 was committed before the symbolic tier was written (commit 6292700), but the same
  author wrote both, so it isn't a blind test. Set 2 also turned out easy for fuzzing (39/45 plain),
  so it's a weaker test than set 1.
