# Copying a previous round's answer

Reference for seed s submitted to the task for seed s+100, seeds 1-10, pairs with identical parameters skipped.

| family | copied answer fails | of |
|---|---|---|
| calc | 9 | 10 |
| crc32 | 10 | 10 |
| csv_norm | 10 | 10 |
| fmt | 10 | 10 |
| forth | 10 | 10 |
| glob_match | 9 | 10 |
| inflate | 9 | 9 |
| ini | 10 | 10 |
| json_min | 9 | 10 |
| leb128 | 9 | 9 |
| lz77 | 9 | 9 |
| rle | 8 | 8 |
| tlv | 9 | 10 |
| utf8_conv | 10 | 10 |
| vm | 10 | 10 |
| wire_frame | 10 | 10 |

leb128 was 0/9 on the first run: its only parameter (the value limit) was never reached by the
generated inputs, so last round's answer still passed. The generator now includes streams at the
limit and one past it, and the row above is the rerun after that fix.
The misses elsewhere (calc, glob_match, json_min, tlv: 1 each) are seed pairs whose parameter
change doesn't show up in the 120 hidden tests.
