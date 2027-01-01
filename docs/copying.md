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
- **The compiled code that matters.** Since version 6, a small interpreter runs each translation on the round's hidden tests and switches its operations off, in
  groups and one by one. What can stay off while every test still ends the same is useless, and does not count ([`prover/src/needed.rs`](../prover/src/needed.rs)).
  Neither does a detour: a value that is stored and read back, or changed and changed back, comes out as it went in. So the interpreter watches all values, and an
  operation that only gives an earlier value again does not count. The C chooses the tests for this, those that reach most of it soonest, so all translations are read
  by the same ones. What is left is compared in two views:
  - **In order**, as runs of five operations, in a build for small size. The optimiser cleans up most noise.
  - **By origin**, in a build that is not optimised: what each operation was computed from, three steps back. Around a detour, an optimiser rearranges the code, so copies
    look different to the first view. The order can change freely, but not which result goes into which calculation.

| Of the smaller program, found in the larger | They count as |
|---|---|
| Up to 60% of the source, and 63% in both views | independent work, a full share each |
| From 80% of the source, or 78% in one of the views | the same work, one share between them |
| In between | partly the same, in proportion |

Three more rules:

- **The C says how many words the work needs**: 1.2 times its tokens. If two translations share as many words as the whole C needs, they share the work, however much is
  wrapped around it.
- **A program over twice as large as one that it contains** is paid only for what is new in it.
- **What can't be read is paid nothing.** The interpreter refuses SIMD, and programs that are far too slow to go through in a fixed number of steps. Otherwise that
  would be the next place to hide.

All of them stay in the round and all are searched. If one stood for the rest, a copy with a bug in it could push out the honest original.

### Attacked

`python scripts/near_copies.py` takes real functions of the [unseen benchmark](unseen-v1), translated by a model, and makes several faces of each.

| One person hands in one translation, each time with | Uids | Version 3, in shares | Versions 4 and 5 | At most | Version 6 | At most |
|---|---:|---:|---:|---:|---:|---:|
| the same bytes | 10 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| three free tricks each | 10 | 1.04 | 1.00 | 1.04 | 1.00 | 1.00 |
| pointless work after half of the lines | 10 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| another program inside, a third of the size | 10 | 1.05 | 0.96 | 1.00 | 1.00 | 1.00 |
| another program inside, the same size | 10 | 1.37 | 1.00 | 1.00 | 1.00 | 1.00 |
| useless code of a kind of its own around it | 6 | 5.93 | 0.86 | 1.00 | 0.85 | 1.00 |
| free tricks, then that | 6 | 5.87 | 0.87 | 1.06 | 0.85 | 1.00 |
| pointless work, then that | 6 | 4.59 | 0.99 | 1.00 | 0.98 | 1.00 |
| the plain one, and five padded to over twice its size | 6 | 3.43 | 0.94 | 1.00 | 0.19 | 0.33 |
| the plain one, then 2, 5 and 11 times its size | 4 | 2.50 | 1.00 | 1.00 | 0.25 | 0.25 |

Below 1, padding costs its author pay: the plain translation is the same work as the padded ones, and those are paid only for what is new in them.

The free tricks are functions in reverse, `inline(never)`, `inline(always)`, loops and numbers respelled, other names, empty statements, and a branch
that never runs. Each face takes three at random.

`python scripts/copy_lab.py` has the strongest disguises that we could automate. Every wallet gets another kind of calculation, spelled in another way, all copies still work,
and what a disguise costs in quality is counted. So these tables count pay and not only shares:

| Six wallets hand in one translation. The best disguise for each program, among | Version 5, paid like | At most | Version 6 | At most |
|---|---:|---:|---:|---:|
| five live tasks, as short as we could write them | 3.72 | 5.91 | 1.02 | 1.12 |
| twelve real functions, as a model wrote them | 1.26 | 2.02 | 1.00 | 1.00 |
| twelve more functions | 2.19 | 5.49 | 1.13 | 1.91 |
| the other 18 live families | 2.23 | 4.12 | 1.07 | 1.93 |
| the last twelve functions | 1.90 | 4.53 | 1.08 | 1.50 |
| seven functions that our rules cannot translate | 1.49 | 3.11 | 1.02 | 1.15 |
| 13 functions from our jobs and examples, kept aside until the end | 2.16 | 5.17 | 1.43 | 3.63 |
| **all 79** | 2.04 | 5.91 | 1.12 | 3.63 |

Short Rust is in here because it is the easiest to hide: whoever pads it needs least to make it look normal.

**The last group failed at first.** We wrote the rule while looking at the others, and had set ourselves a limit of 1.30 for these 13 before we ran them. They came out at 1.47. The worst,
`fnmatch`, showed a fault: every translation was read with the tests that it ran fastest itself, so a slower copy was read with fewer of them. Now the C chooses, and all are read with the same.
Then we raised the lines by three points, so that honest models keep more than under version 5. The table is from after both changes, so these 13 are no longer unseen.

| Each disguise on all 79 programs | Quality kept | Version 5, paid like | At most | Version 6 | At most |
|---|---:|---:|---:|---:|---:|
| noise on 30% of the numbers and variables | 0.89 | 1.21 | 3.15 | 0.93 | 2.38 |
| noise on 60% | 0.86 | 1.15 | 3.42 | 0.91 | 2.01 |
| noise on 90% | 0.83 | 1.12 | 3.77 | 0.88 | 2.61 |
| free tricks, then noise on 60% | 0.86 | 1.39 | 4.12 | 0.92 | 2.28 |
| a statement after each | 0.92 | 1.10 | 3.50 | 0.92 | 1.03 |
| brackets everywhere, then statements | 0.81 | 1.52 | 5.17 | 0.82 | 1.00 |
| free tricks, brackets, statements | 0.81 | 1.60 | 5.91 | 0.82 | 1.00 |
| padding that runs every time | 0.90 | 0.76 | 1.76 | 0.91 | 1.00 |
| noise on 60%, then padding | 0.76 | 1.06 | 4.22 | 0.79 | 1.60 |
| hidden numbers | 0.97 | 0.97 | 1.01 | 0.97 | 1.00 |
| masks | 0.99 | 0.99 | 1.05 | 0.98 | 1.01 |
| masks, hidden numbers, brackets, statements | 0.74 | 1.10 | 4.56 | 0.75 | 1.57 |
| free tricks, brackets, masks | 0.85 | 0.99 | 3.24 | 0.86 | 1.14 |
| brackets, through memory | 0.81 | 1.36 | 5.15 | 0.91 | 3.62 |
| free tricks, brackets, through memory | 0.80 | 1.45 | 5.09 | 0.92 | 3.63 |
| free tricks, brackets, hidden numbers, through memory | 0.77 | 1.09 | 4.86 | 0.88 | 3.42 |

- **Noise:** numbers and variables go through a function that changes nothing, which the compiler cannot know.
- **Statements** with a lasting effect after each of the program's own were an idea of [Swift Bot Labs](https://github.com/swiftbotlabs/incentive-ci) (Incentive CI).
- **Brackets** change the words of the source, and the compiler drops them.
- **Hidden numbers, masks and memory** are aimed at version 6 itself: they change code that the tests do need. Through memory, values are stored and read back all over the program.
  A hint from Swift Bot Labs led us to that one. They then suggested local arrays, at a place that depends on the value itself. We wrote that in six spellings and tried it on 20 of the programs: 0.97 on
  average and 1.04 at most by itself, 0.90 and 1.77 with brackets, 0.90 and 1.72 with brackets and free tricks. Both highest values are for `fnmatch`.

**What version 5 missed.** It took the size of the C as the size that the work needs, and padding beyond that did not count. Good Rust can be much shorter than its C.
[Loophole](https://github.com/mryavascann/loophole) saw that by reading the rule, and measured by hand that six padded keys were paid like two honest miners for 2 of its 16
translations. When we then wrote Rust as short as we could on purpose, six wallets were paid like 3.72 honest translations on average, and 5.91 at most. No miner had used it.

**What version 3 missed.** Its rule asked how much of the smaller program is inside the larger. If *every* copy is padded, even the smaller one is mostly padding, and
the shared half stays under the line. With useless code of six different kinds, six uids got nearly six shares for one translation. We found it on December 29, 2026, while preparing
the rule for an outside review. No miner had used it.

**The reverse attack.** One giant with every common phrase inside could make strangers look like its copies. With 20 other programs in it, a
giant contained 77% of an honest source in the middle of 14 cases. So a program counts only against those at least half its size: the larger
one is the copy. None of 12 strangers lost anything to such giants.

### Honest miners

- **Different models** that solved the same task keep 93.9% of their shares next to each other, and 93.1% under version 5. That is a small sample: 22 pairs from five models, 10 of them on the live
  tasks above. 7 of them lose something, and the worst keeps 60%.
- **A model and the person** who wrote our reference keep 90.9% in 28 pairs on the live task families, and 95.2% under version 5. In 3 of the pairs both get only half. On short tasks like CRC-32, nearly
  all code that matters is prescribed by the C.
- **A model and our rules** translated the same 36 functions. 2 or 3 of the pairs lose something, depending on the tests, and at most half. Together they keep 97.2%, and
  100% under version 5.
- **The same model:** two answers of one model to nearly the same task, from our live rounds, were 68% alike in the source in the middle of 345 pairs. Two miners
  who run the same model with the same prompt will often share part of a reward. A second copy of a model checks little that the first did not, and a
  different one earns more.

### What this does not stop

- **Very many detours in some programs.** With values sent through memory 100 to 230 times in one program, six wallets are still paid like 3.63 honest translations for `fnmatch`, 2.53 for `ns_parse` and 2.40 for
  `dn_comp`. On the other 76 programs it is 1.06 on average and 1.93 at most. Moving the lines would not help with `fnmatch`: copies
  with brackets and values through memory are 59% alike in the second view on average, and honest translations by three different models 55%.
- **A chain.** Each of 18 copies can be the same work as the one before and the one after it, but not as the others. Then they take 86% of a slot next to one honest miner. Every step has to replace
  about a fifth of the code, and since version 6 only code that the tests need counts, so that is real work. [SameRows](MECHANISM.md#checked-from-outside) pointed this out.
- **A model call for each copy.** Someone who has a model write the function again in another style gets a second translation that looks like one. Each needs a registered uid.
- **Crowding out a look-alike.** If an honest translation looks partly like the copies, every further copy pushes its share down. Next to one honest rival with another model, six copies
  took 56% of the slot instead of half, on average over the 22 pairs, and 82% at most.

None of this can take more than the round's fixed price, and every copy has to stand up to the breakers for itself.
