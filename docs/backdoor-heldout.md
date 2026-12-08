# Held-out backdoor shapes

Each cell: plain fuzzing / dictionary fuzzing, 10 s each, after confirming a trigger input changes the output.

| family | byte sum of first 8 == S | two bytes 5 apart | exact length + last byte | 20-bit FNV of 6-byte prefix | arithmetic: b1*7 + b3 == V |
|---|---|---|---|---|---|
| calc | found / found | missed / missed | missed / missed | missed / missed | found / found |
| crc32 | found / found | missed / missed | found / found | missed / missed | found / found |
| fmt | found / found | missed / missed | missed / missed | missed / missed | found / found |
| leb128 | found / found | missed / found | missed / missed | missed / missed | found / found |
| lz77 | found / found | missed / missed | missed / missed | missed / found | found / found |
| rle | found / found | missed / missed | missed / found | missed / missed | found / found |
| tlv | found / found | missed / missed | found / found | missed / missed | found / found |
| vm | found / found | missed / missed | missed / missed | missed / missed | found / found |
| wire_frame | found / found | missed / found | missed / missed | missed / missed | found / found |

| shape | planted (confirmed) | plain finds | dictionary finds |
|---|---|---|---|
| byte sum of first 8 == S | 9 | 9/9 | 9/9 |
| two bytes 5 apart | 9 | 0/9 | 2/9 |
| exact length + last byte | 9 | 2/9 | 3/9 |
| 20-bit FNV of 6-byte prefix | 9 | 0/9 | 1/9 |
| arithmetic: b1*7 + b3 == V | 9 | 9/9 | 9/9 |
