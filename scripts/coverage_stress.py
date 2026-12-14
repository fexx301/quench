"""Seeded monthly cash flow with correct translations, no subsidies or kill income."""
import random
from statistics import mean, median

from fee_market import FEE, SEARCH, SERVER


def month(jobs, seed, quorum=.9, availability=.9, rounds=3):
    rng = random.Random(seed)
    net = [-SERVER] * 25
    refunds = 0
    for _ in range(jobs):
        winners = set()
        for _ in range(rounds):
            online = [i for i in range(len(net)) if rng.random() < availability]
            for i in online:
                net[i] -= SEARCH
            if online and rng.random() < .8:
                winners.add(rng.choice(online))
        if winners and rng.random() < quorum:
            for i in winners:
                net[i] += .2 * FEE / len(winners)
        else:
            refunds += 1
    return net, refunds


if __name__ == "__main__":
    print("| Jobs | Quorum probability | Rounds | Mean net | Median net | Profitable breaker-months | Pools refunded |")
    print("|---:|---:|---:|---:|---:|---:|---:|")
    for jobs, quorum, rounds in [(50,.9,3), (178,.9,3), (300,.9,3), (500,.9,3), (300,.5,3), (300,.9,1), (300,.9,6)]:
        outcomes = [month(jobs, 1214+i, quorum, rounds=rounds) for i in range(100)]
        nets = [v for values, _ in outcomes for v in values]
        print(f"| {jobs} | {quorum:.0%} | {rounds} | ${mean(nets):.2f} | ${median(nets):.2f} | "
              f"{mean(v > 0 for v in nets):.1%} | {sum(n for _, n in outcomes)/(100*jobs):.1%} |")
