#!/usr/bin/env python3
"""Random play over the finished program in the whole circuit (whole.py): fingers on any buttons in any order, with bouncing contacts, sticks and triggers
anywhere, rumble from the simulated computer, any battery from nearly empty to full. Each time all has stood still for a moment, these must hold:

  buttons   the computer sees exactly the buttons that are held, no other and none left over. HOME shares its line with the light
  sticks    each of the four axes and two triggers is where the finger has put it, whatever its neighbours on the switch chip do
  rumble    a motor runs when it was asked to, falls from its full start to the strength it was asked for, and stands still when its time is over
  supply    the chip's 3.3 V hold

    python simulate/at_random.py zephyr.elf                  # 6 rounds of 3 s, about a minute each: it starts anew each time, and some faults show only then
    python simulate/at_random.py zephyr.elf --seed 3 --rounds 1 -v
"""
import argparse
import math
import random
import sys

import whole
from whole import AXES, KEYS, Gamepad

BITS = dict(A=0, B=1, X=3, Y=4, L=6, R=7, SELECT=10, START=11, HOME=12, LS=13, RS=14)
HAT = {(0, 0): 0, (0, 1): 1, (1, 1): 2, (1, 0): 3, (1, -1): 4, (0, -1): 5, (-1, -1): 6, (-1, 0): 7, (-1, 1): 8}
FIELDS = dict(zip(AXES, ("X", "Y", "Z", "Rz", "Brake", "Accelerator")))


def a_round(elf, seed, seconds, tell, edges=False):
    r, bad = random.Random(seed), []
    whole.SPREAD = random.Random(seed) if edges else None
    with Gamepad(elf) as g:
        g.run(1.2)
        out = g.bench.beside.out
        held, home_since, axes, rumble, cell = set(), 0, dict.fromkeys(AXES, 0.0), None, 3.9
        began = g.t

        def wrong(what):
            bad.append(f"seed {seed}, {g.t - began:.3f} s: {what}")
            print(bad[-1], flush=True)

        def do(what):
            tell and print(f"{g.t - began:8.3f} {what}", flush=True)

        def look():
            last = out["reports"][-1]
            data = bytes.fromhex(last["data"])
            got = int.from_bytes(data[13:15], "little")
            want = sum(1 << BITS[b] for b in held if b in BITS)
            hat = HAT[("RIGHT" in held) - ("LEFT" in held), ("UP" in held) - ("DOWN" in held)]
            if (got, data[12]) != (want, hat):
                names = [b for b in BITS if got >> BITS[b] & 1]
                wrong(f"buttons: held are {sorted(held)}, the computer sees {names}, d-pad {data[12]} instead of {hat}")
            for a, share in axes.items():
                if a[1] != "T":         # a round stick can't reach the corners, and the program keeps to the circle too
                    share /= max(1, math.hypot(axes[a[0] + "X"], axes[a[0] + "Y"]))
                v = last["fields"][FIELDS[a]]
                v = v / 1023 if a[1] == "T" else (v - 32768) / 32768
                # it has to learn how far each one goes, so a half-way finger may read as more; the middle is the middle and the side is the side
                if abs(share) < 0.02 and abs(v) > 0.1 or abs(share) > 0.25 and (v * share <= 0 or abs(v) < abs(share) - 0.2):
                    wrong(f"sticks: {a} is at {share:+.2f}, the computer sees {v:+.2f}")
            v = g.volts("+3V3", since=g.t - 0.02)
            if v["min"] < 3.2 or v["max"] > 3.4:
                wrong(f"supply: {v['min']:.3f} to {v['max']:.3f} V")

        def motors():
            for side, k in (("3", 0), ("4", 1)):
                amps = g.rail(f"i(vi_m{side})", since=g.t - 0.01)["mean"] * 1e3
                since = g.t - rumble[0] if rumble else 9
                asked, lasts = (rumble[1 + k], rumble[3]) if rumble else (0, 0)
                if since > lasts + 0.06 and amps > 2:
                    wrong(f"rumble: motor M{side} still takes {amps:.0f} mA, {since - lasts:.2f} s after its end")
                # what a turning motor takes at its full battery is known from the cell; weaker ones must take less
                if 0.12 < since < lasts - 0.02:
                    net = "RUMBLE_L" if side == "3" else "RUMBLE_R"
                    share = g.volts(net, since=g.t - 0.02)["mean"] / 3.3
                    want = min(1, (1.2 + 1.8 * (asked * 255 // 100) / 255) / cell) if asked else 0
                    if abs(share - want) > 0.06:
                        wrong(f"rumble: motor M{side} asked for {asked} %: on for {share:.0%} of the time instead of {want:.0%}")

        while g.t - began < seconds:
            what = r.choices(["button", "release", "axis", "centre", "rumble", "cell", "wait"], [8, 7, 4, 3, 3, 1, 3])[0]
            home_long = "HOME" in held and g.t - home_since > 2
            if home_long or what == "release" and held:
                b = "HOME" if home_long else r.choice(sorted(held))
                held.discard(b)
                do(f"- {b}")
                g.press(KEYS[b], False, bounce_s=r.choice([0, 0.001, 0.004]), rng=r)
            elif what == "button" and len(held) < 6:
                b = r.choice([b for b in KEYS if b not in held])
                held.add(b)
                home_since = g.t if b == "HOME" else home_since
                do(f"+ {b}")
                g.press(KEYS[b], True, bounce_s=r.choice([0, 0.001, 0.004]), rng=r)
            elif what in ("axis", "centre"):
                a = r.choice(list(AXES))
                axes[a] = 0.0 if what == "centre" else r.choice([1, 1, 0.5, r.random()]) * (r.choice([-1, 1]) if a[1] != "T" else 1)
                do(f"{a} {axes[a]:+.2f}")
                g.axis(a, axes[a])
            elif what == "rumble":
                s, w, n = r.choice([0, 20, 60, 100]), r.choice([0, 20, 60, 100]), r.choice([1, 10, 20, 50])
                do(f"rumble {s} {w} for {n * 10} ms")
                g.bench.peer_say("out 3 " + bytes([3, 0, 0, s, w, n, 0, 0]).hex())
                rumble = (g.t + 0.02, s, w, n / 100)
            elif what == "cell" and (not rumble or g.t - rumble[0] > rumble[3] + 0.1):
                cell = r.uniform(3.55, 4.2)
                do(f"battery {cell:.2f} V")
                g.battery(cell)
            quick = r.random() < 0.35
            g.run(r.choice([0.002, 0.005, 0.01]) if quick else r.choice([0.06, 0.08, 0.15] if what != "rumble" else [0.15, 0.25]))   # a motor is given time to fall to its strength
            if not quick:
                look()
                motors()
        # everything let go
        for b in sorted(held):
            g.key(b, False)
        for a in axes:
            g.axis(a, 0)
            axes[a] = 0.0
        held.clear()
        g.run(0.7)
        look()
        motors()
        if g.bench.state()["errors"]:
            wrong(f"the simulator reports {g.bench.state()['errors']}")
        print(f"seed {seed}: {seconds} s, {out['reports_total']} reports, {len(bad)} wrong", flush=True)
    return bad


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("elf")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--rounds", type=int, default=6)
    p.add_argument("--seconds", type=float, default=3)
    p.add_argument("--edges", action="store_true", help="every part at some end of its range, another gamepad each round")
    p.add_argument("-v", action="store_true")
    a = p.parse_args()
    return bool([b for s in range(a.seed, a.seed + a.rounds) for b in a_round(a.elf, s, a.seconds, a.v, a.edges)])


if __name__ == "__main__":
    sys.exit(main())
