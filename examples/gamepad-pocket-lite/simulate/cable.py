#!/usr/bin/env python3
"""The cable, in and out at any moment, while somebody plays over the radio: the finished program in the whole circuit, with a simulated computer on the
radio and another one, or a mere charger, at the USB socket. These must hold:

  comes     0.9 s after the cable went in, the computer on it has a gamepad, and the one on the radio has let go of it
  buttons   whoever has the gamepad sees exactly the buttons that are held, also those held since before the cable came or went
  charger   a charger has no computer in it: the radio goes on
  back      0.2 s after the cable went out the radio calls again
  alive     the program never starts anew, and nothing is reported as wrong

    python simulate/cable.py zephyr.elf [--seed N] [--rounds N] [--seconds S] [-v]        # a round of 6 s takes two minutes
"""
import argparse
import random
import re
import sys

from at_random import BITS, HAT
from whole import KEYS, Gamepad


def a_round(elf, seed, seconds, tell):
    r, bad = random.Random(seed), []
    with Gamepad(elf) as g:
        g.bench.backend._r.cmd(f"sysbus WriteByte {g.symbols['mode'][0] + 1:#x} 1")      # as if switched on with X: the plain gamepad, which the simulated computer can read
        g.run(0.6)
        radio, log = g.bench.beside.out, [g.text()]
        held, began = {}, g.t
        host = f"sysbus.{g.bench.backend.plan['usb']}"

        def wrong(what):
            bad.append(f"seed {seed}, {g.t - began:.3f} s: {what}")
            print(bad[-1], flush=True)

        def do(what):
            tell and print(f"{g.t - began:8.3f} {what}", flush=True)

        def fingers(t):
            """Plays for t seconds; the last 60 ms nothing changes."""
            end = g.t + t
            while g.t < end - 0.06:
                b = r.choice([b for b in KEYS if b != "HOME"])
                down = b not in held
                if down and len(held) > 4:
                    b, down = next(iter(held)), False
                do(("+ " if down else "- ") + b)
                g.key(b, down)
                held[b] = 1
                down or held.pop(b)
                g.run(min(r.choice([0.005, 0.02, 0.1]), max(0.001, end - g.t)))
            g.run(0.06)

        def same(report, who):
            data = bytes.fromhex(report["data"])[-15:]
            got, want = int.from_bytes(data[13:15], "little"), sum(1 << BITS[b] for b in held if b in BITS)
            hat = HAT[("RIGHT" in held) - ("LEFT" in held), ("UP" in held) - ("DOWN" in held)]
            if (got, data[12]) != (want, hat):
                wrong(f"buttons: held are {sorted(held)}, the computer on the {who} sees {got:04x} and d-pad {data[12]} instead of {want:04x} and {hat}")

        def flag(name, size=1):
            """One of the program's own variables."""
            return any(int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]{2})\b", g.bench.backend._r.cmd(f"sysbus ReadBytes {g.symbols[name][0]:#x} {size}")))

        on_radio = radio["ready"]
        on_radio or wrong("alive: the radio has no link to begin with")
        while g.t - began < seconds:
            fingers(r.choice([0.05, 0.2, 0.5]))
            on_radio and same(radio["reports"][-1], "radio")
            charger = r.random() < 0.3
            g.bench.backend._r.cmd(f"{host} Paused {str(charger).lower()}")
            n = len(log)
            do("charger in" if charger else "cable in")
            g.bench.cable(True)
            for _ in range(r.choice([0, 0, 1, 4])):        # a plug goes in with a stutter
                g.run(r.choice([0.001, 0.01, 0.1]))
                g.bench.cable(False)
                g.run(r.choice([0.001, 0.01, 0.1]))
                g.bench.cable(True)
            short = r.random() < 0.3
            fingers(r.choice([0.02, 0.1, 0.3]) if short else 1.0)
            log.append(g.text())                    # the program's words come up to a second late, so they only tell of a new start
            if not short:
                usb = g.bench.state()["usb"]
                if charger:
                    if usb["configured"] or on_radio and not radio["ready"]:
                        wrong("charger: the radio went quiet on a charger")
                    on_radio and same(radio["reports"][-1], "radio")
                elif not usb["configured"] or not usb["report"]:
                    wrong(f"comes: the computer on the cable has no gamepad: {usb}")
                else:
                    same(usb["report"], "cable")
                    if on_radio and radio["ready"]:
                        wrong("comes: the radio kept its link")
                    on_radio = False
            n = len(log)
            do("cable out")
            g.bench.cable(False)
            fingers(0.25)
            log.append(g.text())
            said = "".join(log[n:])
            on_radio = on_radio and radio["ready"]
            if not on_radio and not any(flag("on_air") or flag("host", 4) or g.run(0.01) for _ in range(10)):     # a host that tries again and again leaves gaps
                wrong("back: the radio doesn't call again")
            if "Booting" in said:
                wrong(f"alive: it started anew: {said!r}")
        errors = g.bench.state()["errors"] + g.bench.state()["usb"]["errors"]
        errors and wrong(f"alive: the simulator reports {errors}")
        print(f"seed {seed}: {seconds} s, {len(bad)} wrong", flush=True)
    return bad


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("elf")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--seconds", type=float, default=6)
    p.add_argument("-v", action="store_true")
    a = p.parse_args()
    return bool([b for s in range(a.seed, a.seed + a.rounds) for b in a_round(a.elf, s, a.seconds, a.v)])


if __name__ == "__main__":
    sys.exit(main())
