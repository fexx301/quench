"""Expected monthly per-operator cash flow for a proposed $5 tier, in USD."""
from dataclasses import dataclass, replace
from math import ceil

SERVER, FEE, BOND = 7.09, 5, 5
SEARCH, TRANSLATE = .0033, .0005


@dataclass(frozen=True)
class Market:
    miners: int = 50
    volume: int = 100
    subsidy: float = 0  # monthly emission value per active operator
    active: float = 1
    error: float = .01
    report: float = 1  # probability a discovered mismatch is reported
    quorum: float = 1
    coverage: float = .20


def returns(m):
    """One translation per job. Bad work pays no fee if caught. Hidden misses
    remain a service failure even if they pay. Average across the active pool."""
    t = m.miners // 2
    b = int((m.miners - t) * m.active)
    caught = m.error * m.report if b else 0
    paid = 1 - caught
    translator = (paid * FEE * (.9 - m.coverage) - caught * BOND - TRANSLATE) / t
    breaker = ((paid * FEE * m.coverage * m.quorum + caught * BOND - SEARCH) / b) if b else 0
    def net(share):
        return m.volume * share + m.subsidy - SERVER
    def floor(share):
        if share <= 0:
            return 'none'
        return str(max(0, ceil((SERVER - m.subsidy) / share)))
    return net(translator), net(breaker) if b else -SERVER, m.volume * (m.error - caught), floor(translator), floor(breaker)


def scenarios():
    base = Market()
    for n in (10, 50, 200):
        yield f"{n} miners", replace(base, miners=n)
    for emission in (8, 4, 0):
        yield f"10 jobs, subsidy ${emission}", replace(base, volume=10, subsidy=emission)
    for share in (0, .20):
        yield f"Perfect translators, {share:.0%} coverage fee", replace(base, coverage=share, error=0)
    yield "Half the breakers offline", replace(base, active=.5)
    yield "All breakers offline", replace(base, active=0)
    yield "Coverage vote split", replace(base, quorum=0)
    yield "10% wrong, half of faults hidden", replace(base, error=.1, report=.5)
    yield "10% wrong, every fault hidden", replace(base, error=.1, report=0)


if __name__ == "__main__":
    print("| Scenario | Translator net | Active breaker net | Missed faults | Translator floor | Breaker floor |")
    print("|---|---:|---:|---:|---:|---:|")
    for label, case in scenarios():
        t, b, missed, tf, bf = returns(case)
        bnet = f"${b:.2f}" if case.active else "—"
        print(f"| {label} | ${t:.2f} | {bnet} | {missed:.2f} | {tf} | {bf} |")
