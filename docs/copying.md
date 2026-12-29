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

Two rules keep padding out:

- **The C says how much code the work needs**: 1.2 times its tokens, and as many compiled operations as it has itself. Nothing beyond that makes a program count as larger. If two
  translations share as much code as the whole C needs, they share the work, however much is wrapped around it.
- **A program over twice as large as one that it contains** is paid only for what is new in it.

All of them stay in the round and all are searched. If one stood for the rest, a copy with a bug in it could push out the honest original.

### Attacked

`python scripts/near_copies.py` takes real functions of the [unseen benchmark](unseen-v1), translated by a model, and makes several faces of each.

| One person hands in one translation, each time with | Uids | Version 3, in shares | Version 4 | At most |
|---|---:|---:|---:|---:|
| the same bytes | 10 | 1.00 | 1.00 | 1.00 |
| three free tricks each | 10 | 1.04 | 1.00 | 1.04 |
| pointless work after half of the lines | 10 | 1.00 | 1.00 | 1.00 |
| another program inside, a third of the size | 10 | 1.05 | 0.96 | 1.00 |
| another program inside, the same size | 10 | 1.37 | 1.00 | 1.00 |
| **useless code of a kind of its own around it** | 6 | **5.93** | **0.86** | 1.00 |
| free tricks, then that | 6 | 5.87 | 0.87 | 1.06 |
| pointless work, then that | 6 | 4.59 | 0.99 | 1.00 |
| the plain one, and five padded to over twice its size | 6 | 3.43 | 0.94 | 1.00 |
| the plain one, then 2, 5 and 11 times its size | 4 | 2.50 | 1.00 | 1.00 |

The free tricks are functions in reverse, `inline(never)`, `inline(always)`, loops and numbers respelled, other names, empty statements, and a branch
that never runs. Each face takes three at random.

**Noise in every line** is the strongest disguise that we could automate (`python scripts/noisy_copies.py`). In every copy, about 50 numbers and variables go through a function that
changes nothing, which the compiler cannot know. Each wallet has its own kind of calculation there, and brackets in other places. All copies still work, but they are slower and longer, which costs them part of
their quality mark. So this table counts pay, not only shares:

| Six wallets hand in one translation, each copy with | Shares | Quality kept | Paid like so many honest translations | At most |
|---|---:|---:|---:|---:|
| noise on 30% of the numbers and variables | 1.16 | 0.83 | 0.96 | 1.52 |
| noise on 60% | 1.24 | 0.79 | 0.97 | 1.69 |
| noise on 90% | 1.26 | 0.76 | 0.98 | 2.32 |
| three free tricks, then noise on 60% | 1.38 | 0.78 | 1.09 | 1.67 |
| **whatever pays best for the program, or no disguise** | | | **1.21** | 2.32 |

That is the average over 12 real programs, and the highest of them. So six wallets gain about a fifth, and once in a while more. Adding both comparisons together instead of taking
the higher one would bring the 1.21 down to about 1.04. But twelve pairs of different models that honestly solved the same function would then keep 85% of their shares instead of 93%, and 53% in the worst
case. Those are the miners we want most, so the rule stays as it is.

**What version 3 missed.** Its rule asked how much of the smaller program is inside the larger. If *every* copy is padded, even the smaller one is mostly padding, and
the shared half stays under the line. Our own test had padded copies too, but with other normal programs, and those look alike to the comparison. With useless code of
six different kinds, six uids got nearly six shares for one translation. We found it on December 29, 2026, while preparing the rule for an outside review. No miner had used it.

**The reverse attack.** One giant with every common phrase inside could make strangers look like its copies. With 20 other programs in it, a
giant contained 77% of an honest source in the middle of 14 cases. So a program counts only against those at least half its size: the larger
one is the copy. None of 12 strangers lost anything to such giants.

### Honest miners

- **Different authors:** a model and our rules translated the same 36 functions. None of the pairs counts against the other. On our 23 live task families, a model's translation and
  the one a person wrote lose something in 4 cases, and never more than a quarter of a share. Version 4 changed nothing for any of these 59 pairs.
- **Different models:** six pairs from four models that solved the same function were 51% to 63% alike in the source, so at the edge of independent.
  That is a small sample.
- **The same model:** two answers of one model to nearly the same task, from our live rounds, were 68% alike in the middle of 345 pairs. Two miners
  who run the same model with the same prompt will often share part of a reward. A second copy of a model checks little that the first did not, and a
  different one earns more.

### What this does not stop

Someone who has a model write the function again in another style gets a second translation that looks like one. That is a model call for each
face, and each needs a registered uid. A better disguise than ours may exist too. Neither can take more than the round's fixed price, and every
face has to stand up to the breakers for itself.
