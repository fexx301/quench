"""Can a coalition profit by hiding a counterexample against its own translator, or by planting one?

The coalition owns translator T and breaker B; B has found x* against T. It can report (T dies) or
withhold (T survives until an outside breaker finds x*, probability q per round). All values are
the coalition's total, in units of T's pay. Designs:

  A  Gemini's note: T paid s=1 every round, no vesting; a kill pays the breaker gamma=0.4 of T's
     share from emissions.            report = 0.4           withhold = (1-q)/q
  B  A + vesting: pay vests after V rounds, unvested pay clawed back on a kill.
                                      report = 0.4           withhold = (1-q)^(V+1)/q
  C  bonded bounty: T posts bond b (in QuenchEscrow) and is paid once, P=1, after surviving a
     break window of W rounds. A kill pays the killer T's bond (nothing from emissions), so a
     coalition killing its own T only moves its own bond.
                                      report = 0             withhold = (1-q)^W - b(1-(1-q)^W)

  One price  (quench/round.py settle, scoring 2): a kill pays the killer exactly what the translator loses,
             so in units of that price   report = 1            withhold = (1-q)^W (1-a)

Each closed form is checked by simulation first; then every cell where withholding beats reporting
is printed, and after that what planting a bug earns, under the old rules and the new.
Run: python scripts/withholding.py  (exit 1 if a closed form disagrees with simulation or one price fails)
"""
import random, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

GAMMA = 0.4
QS = [0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5]
AUDIT_RNG = random.Random(20261209)


def first_kill(q, rng, horizon=4000):
    return next((r for r in range(horizon) if rng.random() < q), horizon)


DESIGNS = {
    # name: (param label, params, report EV, closed withhold EV, simulated withhold of one trial)
    "A": ("-", [None], lambda p: GAMMA, lambda q, p: (1 - q) / q, lambda k, p: k),
    "B": ("V", [0, 10, 20, 40], lambda p: GAMMA, lambda q, V: (1 - q) ** (V + 1) / q,
          lambda k, V: max(0, k - V)),
    "C": ("W, b", [(10, 0.0), (10, 1.0), (20, 1.0), (20, 2.0)], lambda p: 0.0,
          lambda q, p: (1 - q) ** p[0] - p[1] * (1 - (1 - q) ** p[0]),
          lambda k, p: 1.0 if k >= p[0] else -p[1]),
    # C without the reveal rule: the coalition commits its witness every round and reveals only if an
    # outsider reveals a kill on T; earliest commit wins, so the coalition recovers its own bond.
    "C-race": ("W, b", [(10, 1.0), (20, 2.0)], lambda p: 0.0,
               lambda q, p: (1 - q) ** p[0], lambda k, p: 1.0 if k >= p[0] else 0.0),
    # Quench emission rounds until December 2026 (scoring 1): T is paid once after surviving W rounds; a kill
    # pays the killer K (in units of T's maturity pay; 0.4/0.6 = 0.67 with one translator and one breaker).
    # A coalition reporting its own bug earns K; withholding earns 1 only if no outsider finds it in W rounds.
    # Quality pay (quench/quality.py) only ever lowers maturity pay below an equal split, so K is 0.67 or more.
    # K = 0.56 is the relative speed bonus it replaced, which paid the faster of two up to 1.2x an equal split.
    # K = 1.67 is a translation at the 0.4 floor.
    "Q-emission": ("W, K", [(3, 0.67), (10, 0.67), (20, 0.67), (20, 0.56), (20, 1.67)], lambda p: p[1],
                   lambda q, p: (1 - q) ** p[0], lambda k, p: 1.0 if k >= p[0] else 0.0),
    # Q-emission plus the pre-payout audit (quench/round.py audit): before T pays, the validator searches it
    # itself and catches the coalition's bug with probability a. a = 0 is a bug the coalition tested against
    # the public auditor and saw it miss; hiding still pays for such bugs when outside discovery q is low.
    "Q-audit": ("W, K, a", [(20, 0.67, 0.0), (20, 0.67, 0.33), (20, 0.67, 0.5), (20, 0.67, 0.9), (20, 0.56, 0.33)], lambda p: p[1],
                lambda q, p: (1 - q) ** p[0] * (1 - p[2]),
                lambda k, p: 1.0 if k >= p[0] and AUDIT_RNG.random() >= p[2] else 0.0),
    # Scoring 2. a is the chance that the validator's own audit finds the bug first.
    "One price": ("W, a", [(20, 0.0), (20, 0.33), (20, 0.9)], lambda p: 1.0,
                  lambda q, p: (1 - q) ** p[0] * (1 - p[1]),
                  lambda k, p: 1.0 if k >= p[0] and AUDIT_RNG.random() >= p[1] else 0.0),
    # Probus (aryarakshit/Probus, Sept 2026): paid every round (EMA weights), kill pays 0.5 of T's score.
    "Probus": ("-", [None], lambda p: 0.5, lambda q, p: (1 - q) / q, lambda k, p: k),
}


def planting(k: int, quality: float = 0.76) -> tuple[float, float]:
    """What a coalition with one of k translators and one of two breakers gains per round by submitting a wrong
    translation that passes the hidden tests and reporting it itself, instead of translating correctly.
    0.76 is the mean quality of 59 live translations. The other breaker is assumed never to report first."""
    from quench import round as rnd
    honest = 0.6 * quality / k
    # Scoring 1: the breaker share (0.4) was split by kills, 1 for a real one and 0.25 for the canary, whoever finds it.
    old = (0.5 * 0.4 + 0.5 * 0.4 * 1 / 1.25) - (honest + 0.5 * 0.4)
    # Scoring 2: the real settlement code, with the canary going to the other breaker in both cases.
    entry = dict(id="t", uid=1, age=rnd.BREAK_WINDOW, part=1 / k, quality=quality)
    matured = rnd.settle([entry], {rnd.CANARY_ID: (3, "")}, [2, 3])[0]
    planted = rnd.settle([entry], {rnd.CANARY_ID: (3, ""), "t": (2, "")}, [2, 3])[0]
    return old, (planted[1] + planted[2]) - (matured[1] + matured[2])


def main():
    rng = random.Random(20261206)
    for name, (_, params, _, closed, one) in DESIGNS.items():
        for p in params:
            for q in (0.05, 0.2, 0.5):
                sim = sum(one(first_kill(q, rng), p) for _ in range(20000)) / 20000
                cf = closed(q, p)
                if abs(sim - cf) > 0.06 * abs(cf) + 0.03:
                    print("closed form wrong:", name, p, q, sim, cf); sys.exit(1)
    for name, (label, params, report, closed, _) in DESIGNS.items():
        print(f"\nDesign {name}: withhold minus report (> 0 means hiding pays)")
        print(f"{label:>16} | " + " ".join(f"q={q:<5}" for q in QS))
        for p in params:
            print(f"{str(p):>16} | " + " ".join(f"{closed(q, p) - report(p):+7.2f}" for q in QS))
    print("\nPlanting a bug and reporting it yourself, minus translating correctly, in shares of a round's emission")
    print(" translators | scoring 1 | scoring 2")
    for k in (1, 2, 3, 5, 10, 20):
        old, new = planting(k)
        print(f"{k:>12} | {old:+9.3f} | {new:+9.3f}")
        if new > 1e-12:
            sys.exit("planting pays")


if __name__ == "__main__":
    main()
