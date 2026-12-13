# Do more breakers catch more faults?

On this sample the answer was no. Each configuration rediscovered all 67 distinct recorded
faults at least once. No team had an exclusive discovery. Replicas had the lowest median
time to the first valid input on this machine. These timings exclude network latency and
cannot establish a performance advantage for independent operators.

The two [round certificates](certificates/) contain 39 recorded canary kills and 28 staged
translator kills, including four translations broken in later rounds. This intentionally
selects known positives. It cannot measure the rate of missed, unknown bugs or false alarms.
Three trials per target and budget give 201 attempts per row. The two budgets use the same
targets and search policies. The shorter run was added after seeing the first tie.

| Configuration | 1.5 worker-seconds, hits | Median hit | 0.3 worker-seconds, hits | Median hit | Short budget cost per hit |
|---|---:|---:|---:|---:|---:|
| One hybrid | 201/201 | 14.96 ms | 201/201 | 14.74 ms | $0.00000167 |
| Two hybrids with different fuzz seeds | 201/201 | 12.56 ms | 201/201 | 12.07 ms | $0.00000167 |
| Symbolic and fuzz specialists | 201/201 | 15.81 ms | 200/201 | 15.19 ms | $0.00000168 |
| Hybrid competing with both specialists | 201/201 | 15.97 ms | 200/201 | 15.74 ms | $0.00000168 |

Every team gets the same aggregate search allowance divided equally among its concurrent
processes. The hybrid gives symbolic search up to half its allowance, then fuzzes with the
remaining time. Each fuzzer uses one native worker. A result arriving after its individual
deadline counts as a miss, including time to minimize the input. The judge replays each hit.
The median uses the fastest successful worker's elapsed search time per attempt, excluding
compilation, dispatch and final confirmation. Process starts can differ. This is a local
simulation of competing strategies, with shared code and no new model calls or miner traffic.

The cost model charges the full reserved time including misses at $0.02 per worker-hour
divided by hits. All four long-budget rows cost $0.00000833 per hit under this assumption.
Actual CPU usage, fees and network costs are outside this model. Timings vary across runs.

From the repository root after setup, reproduce with

```sh
cargo build --release --offline --manifest-path engine/Cargo.toml
python scripts/competition.py --output competition.csv
python scripts/competition.py --budget 0.3 --output competition-short.csv
```

Raw results with winning strategies, byte strings and capacities are in [the first run](competition.csv)
and [the shorter run](competition-short.csv). The first run includes a separate pass on the four
older targets using the same budgets. A prospective comparison should use unseen tasks chosen
by an outside team and independently written breakers.
