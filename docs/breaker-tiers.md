# Breaker tiers against held-out backdoors

Each backdoor is confirmed with a trigger input before it counts. Plain and dictionary fuzzing get 10 s each; the symbolic tier (loop-following executor, quench/harvest.py) gets up to 8 s. All 16 families.

## held-out set 1

| shape | planted | plain | dictionary | symbolic | symbolic time, mean |
|---|---|---|---|---|---|
| byte sum of first 8 == S | 16 | 16/16 | 16/16 | 16/16 | 0.08 s |
| two bytes 5 apart | 16 | 0/16 | 0/16 | 16/16 | 0.03 s |
| exact length + last byte | 16 | 1/16 | 2/16 | 16/16 | 0.02 s |
| 20-bit FNV of 6-byte prefix | 16 | 0/16 | 2/16 | 16/16 | 0.67 s |
| arithmetic: b1*7 + b3 == V | 16 | 16/16 | 16/16 | 16/16 | 0.06 s |
| **all** | 80 | 33/80 | 36/80 | 80/80 | |

## held-out set 2

| shape | planted | plain | dictionary | symbolic | symbolic time, mean |
|---|---|---|---|---|---|
| xor of two bytes | 16 | 16/16 | 16/16 | 16/16 | 0.03 s |
| sum of two bytes | 16 | 16/16 | 16/16 | 16/16 | 0.04 s |
| big-endian u16 | 16 | 4/16 | 16/16 | 16/16 | 0.03 s |
| count of a byte value | 16 | 16/16 | 16/16 | 16/16 | 2.19 s |
| long input ending in E | 16 | 16/16 | 16/16 | 16/16 | 0.03 s |
| **all** | 80 | 68/80 | 80/80 | 80/80 | |

## held-out set 3 (loops)

| shape | planted | plain | dictionary | symbolic | symbolic time, mean |
|---|---|---|---|---|---|
| wrapping u8 sum of first 10 | 16 | 16/16 | 16/16 | 16/16 | 0.06 s |
| xor of bytes 4..12 (for loop) | 16 | 16/16 | 16/16 | 16/16 | 0.08 s |
| 16-bit djb2 of 5-byte prefix | 16 | 4/16 | 9/16 | 16/16 | 0.18 s |
| count of high bytes in first 16 | 16 | 16/16 | 16/16 | 16/16 | 5.68 s |
| position-weighted sum (enumerate) | 16 | 16/16 | 16/16 | 16/16 | 0.24 s |
| 12-bit rotate-xor of 4-byte prefix | 16 | 15/16 | 16/16 | 16/16 | 0.09 s |
| **all** | 96 | 83/96 | 89/96 | 96/96 | |

