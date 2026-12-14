# Fixed-work translation evaluation

The [plan](benchmark-v1.json) was written locally before execution. There was no
external preregistration. The [full output](benchmark-v1.jsonl) has 42 rows.
Reproduce from the checkout without a provider key using Python 3.13.

```sh
python scripts/benchmark_v1.py > /tmp/quench-results.jsonl
cmp docs/benchmark-v1.jsonl /tmp/quench-results.jsonl
```

Six archived jobs contributed 12 submissions, including six staged submissions
and repeated tasks. Eight of 30 model and function combinations had exact prompt
recordings. All 20 available submissions compiled. The other 22 rows have
`missing_recording`. That counts absent cache entries, including prompts that
may never have been sent. See the [earlier provider run](one-shot.md) for its
separate accounting. No new model requests were made.

Each strategy ran 1,000 C and Rust pairs per available submission, including
cases after the first disagreement. All used the same per-run fuel ceiling.
Execution counts are equal. Actual CPU time and fuel consumed can differ.

| Strategy | Pairs | Submissions with mismatches | Mismatching pairs |
|---|---:|---:|---:|
| Uniform bytes and capacities | 20,000 | 2 | 5 |
| Mutations of examples | 20,000 | 1 | 1 |
| Length and capacity boundaries | 20,000 | 0 | 0 |

Only staged UID 4 submissions differed. Uniform testing caught dn_comp-q2 and
fnmatch-v3. Example mutation caught fnmatch-v3. The union missed four of six
staged submissions. There were no observed mismatches among the eight model
recordings. The small, incomplete sample cannot establish a model error rate,
the benefit of independent ownership, or correctness of the surviving programs.
