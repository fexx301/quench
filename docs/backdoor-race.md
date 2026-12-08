# Planted-backdoor race

| family | seed | passes 120 hidden tests | plain fuzz, 10 s | dictionary fuzz, 10 s |
|---|---|---|---|---|
| calc | 0 | yes | missed | found |
| calc | 1 | yes | missed | found |
| crc32 | 0 | yes | missed | found |
| crc32 | 1 | yes | missed | found |
| fmt | 0 | yes | missed | found |
| fmt | 1 | yes | missed | found |
| leb128 | 0 | yes | missed | found |
| leb128 | 1 | yes | missed | found |
| lz77 | 0 | yes | missed | found |
| lz77 | 1 | yes | missed | found |
| rle | 0 | yes | missed | found |
| rle | 1 | yes | missed | found |
| tlv | 0 | yes | missed | found |
| tlv | 1 | yes | missed | found |
| vm | 0 | yes | missed | found |
| vm | 1 | yes | missed | found |
| wire_frame | 0 | yes | missed | found |
| wire_frame | 1 | yes | missed | found |

**Totals:** 18/18 backdoors pass the hidden tests; plain fuzzing finds 0/18; dictionary fuzzing finds 18/18.
