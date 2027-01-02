#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""What different kinds of hosts ask of the gamepad by Bluetooth, and whether it answers by the book (the HID over GATT profile 1.0 and the HID 1.11 class):

  each kind of host reads everything there is and tries wrong things; the answers must be the same for all, and nothing may break
  small      never agrees on longer pieces than 20 bytes, so that the report map comes in many parts
  stubborn   refuses every other rhythm than its own: the gamepad must not nag for ever, and presses arrive all the same
  old        from before Bluetooth 4.2, pairs the old way
  phone      changes its address every few seconds: the gamepad must know it again by its key

    ./questions.py FOLDER         # from build.sh; half a minute"""
import multiprocessing
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import air

ROOT = Path(__file__).resolve().parents[2]
KINDS = ("ordinary", "small", "stubborn", "phone", "old")
said = []


def check(ok, *what):
    said.append(" ".join(map(str, ("ok " if ok else "BAD", *what))))


def c_bytes(name):
    """The report map as the program has it, by the compiler's own word."""
    with tempfile.TemporaryDirectory() as d:
        c = Path(d) / "t.c"
        c.write_text('#include <stdio.h>\n#include "pad_report.h"\n#include "report.h"\n'
                     f"int main(void) {{ for (unsigned i = 0; i < sizeof({name}); i++) printf(\"%02x\", {name}[i]); }}\n")
        subprocess.run(["gcc", "-I", ROOT / "src", "-o", f"{d}/t", c, ROOT / "src/report.c", "-lm"], check=True)
        return bytes.fromhex(subprocess.run([f"{d}/t"], capture_output=True, text=True, check=True).stdout)


def play(folder, lines, ms, seed=5):
    out = {who: [(t, x) for t, w, x in lines if w == who] for who in ("pad", "h1", "h2")}
    with tempfile.TemporaryDirectory() as d:
        return air.simulate(folder, Path(d), out, {"h1": [], "h2": []}, ms, seed, 100)[0]


def asked_by(folder, sinput, kind):
    air.HOSTS["h1"] = kind if kind in ("phone", "old") else "host"
    first = [(5, "pad", "+ B")] if sinput else []
    how = [(0, "h1", kind)] if kind in ("small", "stubborn") else []
    log = play(folder, [*how, (0, "h1", "new"), (1, "h1", "on"), *first, (10, "pad", "+ HOME"), (60, "pad", "- HOME"), (1000, "pad", "- B"), (4000, "h1", "ask"),
                        (20000, "pad", "+ A"), (20200, "pad", "- A"), (20400, "pad", "+ Y"), (20600, "pad", "- Y")], 21000)
    h1, pad = [x for _, w, x in log if w == "h1"], [x for _, w, x in log if w == "pad"]
    name = f"{'SInput' if sinput else 'standard'}, {kind}:"
    check("asked" in h1, name, "asked to the end")
    all_, by = {}, {}
    for x in h1:
        if m := re.match(r"(\d+) (\S+): (.*)", x):
            by[m[1], m[2]] = by.get((m[1], m[2]), "") + m[3]        # a long one comes in several lines
    for (_, what), x in by.items():
        all_.setdefault(what, []).append(x)
    told = {k: v for k, v in all_.items() if k not in ("2a05", "2b29", "2902")}
    get = lambda k: bytes.fromhex(all_.get(k, [""])[0]) if "error" not in all_.get(k, [""])[0] else b"?"       # noqa: E731
    want = c_bytes("sinput_report_map" if sinput else "pad_report_map")
    check(get("2a4b") == want, name, f"report map, {len(want)} bytes")
    check(get("2a4a")[:2] == b"\x11\x01" and len(get("2a4a")) == 4, name, "HID information", get("2a4a").hex())
    check(get("2a4e") == b"\1", name, "protocol mode")
    check(len(get("2a50")) == 7 and get("2a50")[0] in (1, 2), name, "PnP number", get("2a50").hex())
    check(len(get("2a19")) == 1 and 0 < get("2a19")[0] <= 100, name, "battery", get("2a19").hex())
    check(get("2a01") == (964).to_bytes(2, "little"), name, "looks like a gamepad")
    check(b"Boardman" in get("2a00") or b"Pad" in get("2a00"), name, "name", get("2a00"))
    refs = sorted(all_.get("2908", []))
    check(len(refs) == len(all_.get("2a4d", [])) == (3 if sinput else 2) and len(set(refs)) == len(refs), name, "every report says which it is", refs)
    odd = {k: [x for x in v if "error" in x] for k, v in all_.items()}
    check(all(k in ("2a4c", "2a05") for k, v in odd.items() if v), name, "all can be read but the control point", {k: v for k, v in odd.items() if v})
    says = {k: next((int(x.rsplit(" ", 1)[1]) for x in h1 if x.startswith(k + ": error")), None) for k in ("rumble, answered", "rumble, too short", "rumble, too long", "rumble, from its middle", "nothing there")}
    check(says["rumble, answered"] == 0 and (says["rumble, too long"] or kind == "small") and says["rumble, from its middle"] and says["nothing there"] == 1 and None not in says.values(), name, "wrong things are refused", says)
    ins = [x for x in h1 if x.startswith("in ")]
    check(any("Halting" in x or "ASSERT" in x for x in pad) is False and "disconnected" not in " ".join(pad), name, "the link stands")
    turns = [x for x in pad if x.startswith(("a turn", "connected"))]
    check(len(turns) < 6, name, "rhythm:", turns)
    if not (sinput and kind == "small"):
        check(len(set(ins[-4:])) >= 3, name, "A and Y arrive")
    return told


def steam(folder):
    """SDL, and with it Steam, asks an SInput gamepad what it can do, and leaves it alone without an answer. Here in the middle of wild play, 40 times."""
    air.HOSTS["h1"] = "host"
    asks = [(8000 + 97 * k, "h1", "features") for k in range(40)]
    wild = [(7000 + 13 * k, "pad", f"stick {k % 2} {k % 7 / 7:.2f} {k % 5 / 5:.2f}") for k in range(500)]
    log = play(folder, sorted([(0, "h1", "new"), (1, "h1", "on"), (5, "pad", "+ B"), (10, "pad", "+ HOME"), (60, "pad", "- HOME"), (1000, "pad", "- B"), *asks, *wild],
                              key=lambda x: x[0]), 14000)
    h1 = [x for _, w, x in log if w == "h1"]
    asked, got = sum(x == "asks for its features: 0" for x in h1), [x for x in h1 if x.startswith("answer")]
    check(asked == 40 and len(got) >= 40 and set(got) == {"answer 63: 02 0100"}, f"Steam: asks {asked} times in the middle of play and gets {len(got)} answers", set(got))


def phones(folder):
    """Comes back six times over two minutes, each time under another address, also after the gamepad slept."""
    air.HOSTS["h1"] = "phone"
    lines = [(0, "h1", "new"), (1, "h1", "on"), (10, "pad", "+ HOME"), (60, "pad", "- HOME"), (5000, "h1", "known")]
    for k in range(6):
        t = 12000 + 18000 * k
        lines += [(t, "h1", "off"), (t + 9000, "h1", "on"), (t + 15000, "pad", "+ A"), (t + 15100, "pad", "- A")]
    log = play(folder, sorted(lines, key=lambda x: x[0]), 125000)
    h1, pad = [x for _, w, x in log if w == "h1"], [x for _, w, x in log if w == "pad"]
    check(sum(x == "paired and remembered" for x in pad) == 1, "phone: pairs once")
    check(sum(x == "encrypted" for x in h1) == 7, "phone: is known again six times under new addresses", sum(x == "encrypted" for x in h1))
    check(sum(x.startswith("in ") and x.endswith("0100") for x in h1) == 6, "phone: A arrives each time")


def both(folder):
    """One phone pairs with both gamepads that it can be, the standard and the SInput one, and keeps both."""
    air.HOSTS["h1"], lines, t = "phone", [(0, "h1", "new"), (1, "h1", "on")], 10
    for k, b in enumerate("BABA"):
        lines += [(t, "pad", f"+ {b}"), (t + 5, "pad", "+ HOME"), (t + 60, "pad", "- HOME"), (t + 1500, "pad", f"- {b}"), (t + 9000, "pad", "+ Y"), (t + 9100, "pad", "- Y"),
                  (t + 9500, "h1", "known"), (t + 10000, "pad", "+ HOME"), (t + 13500, "pad", "- HOME")]
        lines += [(t + 14000, "h1", "new")] if k == 0 else []
        t += 15000
    lines.sort(key=lambda x: x[0])
    log, stopped = air.play(folder, lines, t, 9, 100)
    pad, h1 = [x for _, w, x in log if w == "pad"], [(a, x) for a, w, x in log if w == "h1"]
    check(not stopped and sum(x == "paired and remembered" for x in pad) == 2 and not any("fail" in x for x in pad), "both gamepads: one phone pairs once with each", stopped or "")
    heard = [any(15000 * k + 9000 < a < 15000 * k + 9300 and x.startswith("in ") and ("08" in x[20:] or "10" in x[20:]) for a, x in h1) for k in range(4)]
    check(all(heard), "both gamepads: Y arrives as SInput, standard, SInput, standard", heard)


def task(what):
    """One of them, in a process of its own. Gives what it said and what it returned."""
    said.clear()
    name, *more = what
    got = globals()[name](Path(sys.argv[1]).resolve(), *more)
    return list(said), got


if __name__ == "__main__":
    tasks = [("steam",), ("both",), ("phones",), *(("asked_by", s, k) for s in (False, True) for k in KINDS)]
    with multiprocessing.Pool(3) as pool:
        out = dict(zip(tasks, pool.map(task, tasks, 1)))
    for t, (words, _) in out.items():
        print(*words, sep="\n")
    said.clear()
    for s in (False, True):
        check(all(out["asked_by", s, k][1] == out["asked_by", s, KINDS[0]][1] for k in KINDS), f"{'SInput' if s else 'standard'}: all kinds are told the same")
    print(*said, sep="\n")
    sys.exit(any(x.startswith("BAD") for words in (said, *(w for w, _ in out.values())) for x in words))
