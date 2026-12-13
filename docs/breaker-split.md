# Breaker methods, separately, on the live targets

Run on December 13, 2026 over the server's round log (161 rounds of validator A). Every target is a
translation that passed the hidden tests and is wrong somewhere: each round's planted canary
(a backdoor or a mutant of a surviving translation) and the staged backdoor translator's Rust (uid 4).

**Result: neither method catches everything; together they catch all 241.** The symbolic tier solves
the guard a backdoor hides behind, and finds all 152 backdoors; the fuzzer misses 33 of them. The
fuzzer finds all 89 mutants, where a change in arithmetic shows up on many inputs; the symbolic tier,
built for guards, finds 9. The live breaker runs both, symbolic first, which is why the subnet's canary
and backdoor kills come from one process. A market that pays per kill rewards whichever method finds
what the others miss, instead of fixing one method in a validator's code where translators can
rehearse against it.


241 targets from the live round log (rounds 8616010–8650364); each method alone, 5 s, the live breaker's 64-seed corpus. `scripts/breaker_split.py`.

| target | n | symbolic | fuzzing | only symbolic | only fuzzing |
|---|---|---|---|---|---|
| canary backdoor | 60 | 60 | 43 | 17 | 0 |
| canary mutant | 89 | 9 | 89 | 0 | 80 |
| staged backdoor translator | 92 | 92 | 76 | 16 | 0 |
| **all** | 241 | 161 | 208 | 33 | 80 |

Caught only by symbolic (33):
- canary backdoor, `rle`, round 8617231
- canary backdoor, `crc32`, round 8617345
- canary backdoor, `rle`, round 8617518
- canary backdoor, `wire_frame`, round 8618627
- canary backdoor, `ini`, round 8619358
- canary backdoor, `leb128`, round 8621894
- canary backdoor, `dn_expand`, round 8622779
- staged backdoor translator, `dn_expand`, round 8622779
- canary backdoor, `vm`, round 8623094
- canary backdoor, `siphash`, round 8623169
- canary backdoor, `csv_norm`, round 8623241
- staged backdoor translator, `b64tool`, round 8623763
- staged backdoor translator, `forth`, round 8623910
- staged backdoor translator, `tlv`, round 8624064
- canary backdoor, `fmt`, round 8624708
- staged backdoor translator, `siphash`, round 8625042
- canary backdoor, `inflate`, round 8625187
- staged backdoor translator, `inflate`, round 8625187
- canary backdoor, `crc32`, round 8625493
- staged backdoor translator, `b64tool`, round 8625640
- canary backdoor, `utf8_conv`, round 8625716
- canary backdoor, `json_min`, round 8648421
- canary backdoor, `lz77`, round 8648604
- staged backdoor translator, `crc32`, round 8648725
- staged backdoor translator, `fmt`, round 8648972
- staged backdoor translator, `calc`, round 8649147
- staged backdoor translator, `fmt`, round 8649269
- staged backdoor translator, `calc`, round 8649330
- staged backdoor translator, `b64tool`, round 8649638
- staged backdoor translator, `csv_norm`, round 8649699
- staged backdoor translator, `dn_expand`, round 8650000
- canary backdoor, `ini`, round 8650122
- staged backdoor translator, `dn_expand`, round 8650185

Caught only by fuzzing (80):
- canary mutant, `wire_frame`, round 8616010
- canary mutant, `vm`, round 8616063
- canary mutant, `crc32`, round 8616121
- canary mutant, `lz77`, round 8616185
- canary mutant, `vm`, round 8616243
- canary mutant, `wire_frame`, round 8616298
- canary mutant, `wire_frame`, round 8616357
- canary mutant, `calc`, round 8616474
- canary mutant, `leb128`, round 8616592
- canary mutant, `fmt`, round 8616706
- canary mutant, `lz77`, round 8616820
- canary mutant, `crc32`, round 8616871
- canary mutant, `leb128`, round 8616922
- canary mutant, `vm`, round 8617002
- canary mutant, `fmt`, round 8617061
- canary mutant, `vm`, round 8617117
- canary mutant, `lz77`, round 8617176
- canary mutant, `vm`, round 8617289
- canary mutant, `tlv`, round 8617404
- canary mutant, `crc32`, round 8618141
- canary mutant, `calc`, round 8618208
- canary mutant, `wire_frame`, round 8618271
- canary mutant, `lz77`, round 8618327
- canary mutant, `tlv`, round 8618516
- canary mutant, `csv_norm`, round 8618719
- canary mutant, `utf8_conv`, round 8618778
- canary mutant, `utf8_conv`, round 8618841
- canary mutant, `tlv`, round 8618901
- canary mutant, `tlv`, round 8619023
- canary mutant, `rle`, round 8619086
- canary mutant, `fmt`, round 8619147
- canary mutant, `url_norm`, round 8619166
- canary mutant, `rle`, round 8621827
- canary mutant, `rle`, round 8622047
- canary mutant, `crc32`, round 8622120
- canary mutant, `vm`, round 8622189
- canary mutant, `tlv`, round 8622293
- canary mutant, `tlv`, round 8622340
- canary mutant, `inflate`, round 8622423
- canary mutant, `siphash`, round 8622706
