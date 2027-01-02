"""The questions of circuit.py again, with every part at the end of its range at once.    python edges.py [ROUNDS] [--seed N]

Each round draws one gamepad: every resistor and capacitor, every assumed value, the cell and the temperature, three times in four at one end of its range
and else anywhere between. Prints the lowest and highest answer of all rounds, and says what was drawn where one leaves its limits. The limits are wider
than circuit.py's: there they say "as designed", here "it still works"."""
import argparse
import collections
import concurrent.futures
import random
import re
import sys

import circuit

# the resistors are 1 % ones (and drift by half a percent from cold to hot), X7R capacitors 10 % and 15 % with the temperature; of the 10 uF ones as
# little as 40 % is left at 4 V (small X5R parts lose that much: assumed, the maker's curve wasn't read)
PARTS = {"R": (0.985, 1.015), "C": (0.76, 1.24), "10u": (0.4, 1.2)}
RANGE = dict(
    line=(40e-12, 110e-12), switch=(50, 300),           # the data sheet promises nothing at 3.3 V: 180 ohm at most at 4.5 V, more here
    hall=(7e3, 14e3),                                   # the data sheet names only the usual 10 k
    motor=(22, 45), coil=(0.1e-3, 1e-3),                # 1027 motors of different makers: assumed
    n_gate=(0.65, 1.45), n_ohm=(0.01, 0.04),            # AO3400A's data sheet
    p_gate=(0.5, 1.3),                                  # AO3401A's
    cell=(3.3, 4.2), way=(0.2, 0.9),                    # an old cell in the cold has several times the resistance of a new one (assumed)
    regulator=(3, 14), load=(5e-3, 25e-3),
    pull=(11e3, 16e3), home=(20e-12, 150e-12),
    temp=(-10, 50))
LIMITS = {  # as the program and the parts need it
    "Stick filter": (0, 800), "Trigger filter": (0, 2500), "A button pair": (0, 250), "START pressed": (0, 1.5), "The right stick": (0, 4),
    "Battery reading": (2.0, 2.2), "Its time to settle": (0, 400), "What the divider": (0, 5), "Lowest motor supply": (2.7, 4.2), "Lowest sensor supply": (2.3, 3.3),
    "Rumble motor, steady": (40, 130), "Rumble motor held": (60, 250), "The switch's voltage": (0, 60), "Highest voltage": (0, 20), "Charging": (3, 6), "That is": (0.1, 0.5),
    "Cell in backwards": (0, 20), "The same with the cable": (0, 12), "Voltage on the board's side": (0, 1.8), "Light": (0.5, 6), "HOME's line": (0, 8)}


def draw(seed):
    r = random.Random(seed)
    end = lambda lo, hi: r.choice((lo, hi)) if r.random() < 0.75 else r.uniform(lo, hi)       # noqa: E731
    return {k: end(*v) for k, v in RANGE.items()}, collections.defaultdict(lambda: None), r.random()


def one(seed):
    u, _, more = draw(seed)
    r, usual, parts = random.Random(more), circuit.value, {}

    def value(ref):
        v = usual(ref)
        kind = "10u" if v == 10e-6 else ref[0]
        if ref not in parts:
            lo, hi = PARTS[kind]
            parts[ref] = r.choice((lo, hi)) if r.random() < 0.75 else r.uniform(lo, hi)
        return v * parts[ref]
    circuit.value, circuit.U = value, u
    try:
        rows = [row for q in QUESTIONS for row in q()]
    finally:
        circuit.value = usual
    return u, parts, rows


QUESTIONS = (circuit.stick, circuit.trigger, circuit.turns, circuit.battery_reading, circuit.rail, circuit.rumble, circuit.backwards, circuit.light)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("rounds", type=int, nargs="?", default=40)
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args()
    got, bad = collections.defaultdict(list), 0
    with concurrent.futures.ProcessPoolExecutor() as pool:
        for seed, (u, parts, rows) in zip(range(a.seed, a.seed + a.rounds), pool.map(one, range(a.seed, a.seed + a.rounds))):
            for what, v, unit, *_ in rows:
                short = next(k for k in LIMITS if what.startswith(k))
                got[short].append((v, unit))
                lo, hi = LIMITS[short]
                if not lo <= v <= hi:
                    bad += 1
                    print(f"round {seed}: {what}: {v:.3g} {unit}, wanted {lo} to {hi}. Drawn: " + ", ".join(f"{k} {x:.3g}" for k, x in {**u, **parts}.items()))
    print("| What | Lowest | Highest | Wanted |\n|---|---|---|---|")
    for k, v in got.items():
        unit = re.sub(r" \(.*", "", v[0][1])
        print(f"| {k} | {min(v)[0]:.3g} | {max(v)[0]:.3g} {unit} | {LIMITS[k][0]} to {LIMITS[k][1]} |")
    print(f"{a.rounds} gamepads, {bad} answers outside")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
