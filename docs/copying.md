# Copying a previous round's answer

Reference for seed s submitted to the task for seed s+100, seeds 1-10, pairs with identical task C skipped.

| family | copied answer fails | of |
|---|---|---|
| b64tool | 10 | 10 |
| calc | 10 | 10 |
| crc32 | 10 | 10 |
| csv_norm | 10 | 10 |
| dn_expand | 10 | 10 |
| fmt | 10 | 10 |
| forth | 10 | 10 |
| glob_match | 10 | 10 |
| hexdump | 10 | 10 |
| inet_pton | 10 | 10 |
| inflate | 10 | 10 |
| ini | 10 | 10 |
| json_min | 10 | 10 |
| leb128 | 10 | 10 |
| lz77 | 10 | 10 |
| rle | 10 | 10 |
| siphash | 10 | 10 |
| tar_list | 10 | 10 |
| tlv | 10 | 10 |
| url_norm | 10 | 10 |
| utf8_conv | 10 | 10 |
| vm | 10 | 10 |
| wire_frame | 10 | 10 |

## Near copies in the same round

One person with ten uids could hand in one translation ten times, each with a small change so that it compiles to other bytes. Since scoring
version 3, what translations have in common is paid once, however many uids hand it in. [`quench/alike.py`](../quench/alike.py) compares every
two survivors of a round in two ways, and either is enough:

- **The source**, with every name as `x` and every number as `0`, without comments and attributes, as overlapping runs of six words.
- **The compiled code**, built without the author's `inline` wishes, as runs of five operations without their operands, less what the compiler
  puts into every translation.

| Of the smaller program, found in the larger | They count as |
|---|---|
| Source up to 60%, compiled up to 70% | independent work, a full share each |
| Source from 80%, or compiled from 85% | the same work, one share between them |
| In between | partly the same, in proportion |

All of them stay in the round and all are searched. If one stood for the rest, a copy with a bug in it could push out the honest original.

### Attacked

`python scripts/near_copies.py` takes real functions of the [unseen benchmark](unseen-v1), translated by a model, and makes ten faces of each.
Version 2 paid ten shares for ten faces that compile to other bytes.

| Ten uids hand in one translation, each with | Code | Earn together, in shares | At most |
|---|---:|---:|---:|
| the same bytes | 1.0x | 1.00 | 1.00 |
| three free tricks each | 1.1x | 1.03 | 1.09 |
| pointless work after half of the lines | 1.7x | 1.00 | 1.00 |
| another program inside, a third of the size | 1.7x | 1.05 | 1.16 |
| another program inside, the same size | 2.0x | 1.33 | 1.65 |

The free tricks are functions in reverse, `inline(never)`, `inline(always)`, loops and numbers respelled, other names, empty statements, and a branch
that never runs. Each face takes three at random. Stuffing also costs quality, because twice the C's code earns fewer marks.

**The reverse attack.** One giant with every common phrase inside could make strangers look like its copies. With 20 other programs in it, a
giant contained 77% of an honest source in the middle of 14 cases. So a program counts only against those at least half its size: the larger
one is the copy. None of 12 strangers lost anything to such giants.

### Honest miners

- **Different authors:** a model and our rules translated the same 36 functions. None of the pairs counts against the other.
- **Different models:** six pairs from four models that solved the same function were 51% to 63% alike in the source, so at the edge of independent.
  That is a small sample.
- **The same model:** two answers of one model to nearly the same task, from our live rounds, were 68% alike in the middle of 345 pairs. Two miners
  who run the same model with the same prompt will often share part of a reward. A second copy of a model checks little that the first did not, and a
  different one earns more.

### What this does not stop

Someone who has a model write the function again in another style gets a second translation that looks like one. That is a model call for each
face, and each needs a registered uid. A better disguise than ours may exist too. Neither can take more than the round's fixed price, and every
face has to stand up to the breakers for itself.
