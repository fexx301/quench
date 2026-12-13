# Breaker tiers against held-out backdoors

**Re-run, Dec 13 2026, symbolic tier only, current `quench/harvest.py`, all 23 families**
(`scripts/breaker_tiers_symbolic.py`): set 1 115/115 (mean 0.02 s), set 2 115/115 (0.07 s), set 3 138/138
(0.08 s), so 368/368. The tables below are the original run over 20 families with the Python fuzzer;
the fuzzing columns were not re-run, because breakers now fuzz with the native engine.

Each backdoor is confirmed with a trigger input before it counts. Plain and dictionary fuzzing get 10 s each; the symbolic tier (loop-following executor, quench/harvest.py) gets up to 8 s. All 20 families, each wrapped in its generated output stage.

## held-out set 1

| shape | planted | plain | dictionary | symbolic | symbolic time, mean |
|---|---|---|---|---|---|
| byte sum of first 8 == S | 20 | 20/20 | 20/20 | 20/20 | 0.08 s |
| two bytes 5 apart | 20 | 0/20 | 2/20 | 20/20 | 0.03 s |
| exact length + last byte | 20 | 2/20 | 3/20 | 20/20 | 0.02 s |
| 20-bit FNV of 6-byte prefix | 20 | 1/20 | 1/20 | 20/20 | 0.66 s |
| arithmetic: b1*7 + b3 == V | 20 | 20/20 | 20/20 | 20/20 | 0.06 s |
| **all** | 100 | 43/100 | 46/100 | 100/100 | |

## held-out set 2

| shape | planted | plain | dictionary | symbolic | symbolic time, mean |
|---|---|---|---|---|---|
| xor of two bytes | 20 | 20/20 | 20/20 | 20/20 | 0.03 s |
| sum of two bytes | 20 | 20/20 | 20/20 | 20/20 | 0.04 s |
| big-endian u16 | 20 | 4/20 | 20/20 | 20/20 | 0.03 s |
| count of a byte value | 20 | 20/20 | 20/20 | 20/20 | 2.12 s |
| long input ending in E | 20 | 20/20 | 20/20 | 20/20 | 0.03 s |
| **all** | 100 | 84/100 | 100/100 | 100/100 | |

## held-out set 3 (loops)

| shape | planted | plain | dictionary | symbolic | symbolic time, mean |
|---|---|---|---|---|---|
| wrapping u8 sum of first 10 | 20 | 20/20 | 20/20 | 20/20 | 0.05 s |
| xor of bytes 4..12 (for loop) | 20 | 20/20 | 20/20 | 20/20 | 0.07 s |
| 16-bit djb2 of 5-byte prefix | 20 | 5/20 | 9/20 | 20/20 | 0.15 s |
| count of high bytes in first 16 | 20 | 20/20 | 20/20 | 20/20 | 4.77 s |
| position-weighted sum (enumerate) | 20 | 20/20 | 20/20 | 20/20 | 0.20 s |
| 12-bit rotate-xor of 4-byte prefix | 20 | 19/20 | 19/20 | 20/20 | 0.08 s |
| **all** | 120 | 104/120 | 108/120 | 120/120 | |

