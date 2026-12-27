"""Timer <-> GPIO pin links (alternate functions) from ST's per-chip pin tables.

Renode's STM32 files wire a timer's channel outputs to the pins that carry them (timer2: `0 -> gpioPortA#00@01 |
gpioPortA#05@01`, channel 1 on PA0 and PA5 with alternate function 1) and each such pin back to the timer's input
(gpioPortA: `0 -> timer2@00`). No SVD states which pin carries which signal; ST's data does, per peripheral:
embassy-rs/stm32-data-generated `pins: [{pin: PA0, signal: CH1, af: 1}]` (read by stdata.py, under dl/).

Nothing here names a signal. From the examples (Renode's files, with their chips' ST tables) it learns:
- which signals an output or input carries: for (timer class, GPIO class, output k), the signals every one of whose
  pins the example lists on that output, in every example that has the signal (TIM1's output 0: CH1 and CH1N);
- what the number after `@` is, per GPIO class: the alternate-function number (STM32_GPIOPort) or the timer's
  instance number (STM32F1GPIOPort, whose AFIO remaps instead of numbering functions).
A key is used only when EXAMPLES chips show it; the links no learned signal explains are counted ("unexplained"),
not used to refuse a key."""
from __future__ import annotations

import re
from functools import lru_cache

import stdata

EXAMPLES = 2          # chips that must show a (class, GPIO class, output) before it is used on another chip
PIN = re.compile(r"^P([A-Z])(\d+)$")


@lru_cache(maxsize=None)
def st_pins(device: str) -> dict:
    """{base address: {"name": ST name, "pins": {(port letter, pin, signal): af}}} over the ST parts an SVD's
    device name stands for: the union of their packages (a smaller package only lacks pins); a (pin, signal)
    whose AF differs between parts is left out."""
    seen, bad = {}, set()
    for f in stdata.chips(device):
        _, core = stdata.device_pattern(device)
        c = stdata._core(stdata._chip(f), core)
        for p in c["peripherals"]:
            if p.get("address") is None:
                continue
            d = seen.setdefault(p["address"], {"name": p["name"], "pins": {}})
            for x in p.get("pins") or ():
                m = PIN.match(x["pin"])
                if not m:
                    continue
                key = (m.group(1), int(m.group(2)), x["signal"])     # F1 remaps through AFIO: no AF number (None)
                if d["pins"].setdefault(key, x.get("af")) != x.get("af"):
                    bad.add((p["address"], key))
    for a, key in bad:
        seen[a]["pins"].pop(key, None)
    return seen


def _number(name: str):
    m = re.search(r"(\d+)$", name or "")
    return int(m.group(1)) if m else None


def _port_letter(st: dict, addr):
    m = re.fullmatch(r"GPIO([A-Z])", (st.get(addr) or {}).get("name", ""))
    return m.group(1) if m else None


def _examples(pairs_links):
    """(chip, ST table, timer block, ST name, [(output, port letter, pin, at)], direction) per example link set."""
    for chip, device, R in pairs_links:
        st = st_pins(device)
        if not st:
            continue
        for bn, e in R.items():
            if e.get("addr") is None:
                continue
            for c, tn, idx in e.get("links", []):
                base, _, pin = tn.partition("#")
                t = R.get(base) or {}
                if pin and _port_letter(st, t.get("addr")) and e["addr"] in st:          # timer k -> port#pin@x
                    for x in idx:
                        yield chip, st, e["type"], t.get("type"), "out", e["addr"], c, _port_letter(st, t["addr"]), int(pin), x
                elif not pin and c.isdigit() and _port_letter(st, e["addr"]) and t.get("addr") in st:   # pin -> timer@k
                    for k in idx:
                        yield chip, st, t["type"], e["type"], "in", t["addr"], str(k), _port_letter(st, e["addr"]), int(c), None


FIT = 0.5            # an example most of whose pins carry none of the timer's signals in its ST table is paired
                     # with another chip's table (as Renode's stm32wba52 file once was, with a U5 SVD): it is not used
AT_AGREE = 0.9       # share of a GPIO class's links whose @ must read one way (AF or timer number) to use it
# What the number after @ means for a GPIO class no example teaches (only one chip has it, and leave-one-out leaves
# that one out), from the class's own source: STM32F1GPIOPort routes a pin to the alternate function whose number
# is the timer's (its GPIOAlternateFunction passes a signal only when `number == activeFunction`, the AFIO remap
# setting a timer number; renode-infrastructure src/Emulator/Peripherals/Peripherals/GPIOPort/STM32F1GPIOPort.cs).
CLASS_AT = {"GPIOPort.STM32F1GPIOPort": "instance"}


def learn(examples) -> dict:
    """examples: [(chip, SVD device name, read_repl result)]. {"signals": {(timer class, port class, direction,
    output): signals}, "at": {port class: "af" | "instance"}, "unexplained": links no learned signal accounts for
    (a pin of another package, or a link ST's table does not support)}.

    A signal belongs to an output when every example timer that has the signal lists at least one of its pins
    on that output (TIM2's ETR shares CH1's pins, but TIM3's ETR pin PD2 is not on output 0: ETR is no output's).
    An example's file may list fewer pins than ST's table has (it is for one package; the SVD is for a line)."""
    lists = {}        # (key, chip, timer address) -> set of (letter, pin)
    votes = {}
    tables = {}
    fit = {}
    for chip, st, tt, pt, d, ta, o, letter, pin, x in _examples(examples):
        f = fit.setdefault(chip, [0, 0])
        f[0] += any((L, p) == (letter, pin) for (L, p, _) in st[ta]["pins"])
        f[1] += 1
    misfit = {c for c, (ok, n) in fit.items() if ok < FIT * n}
    for chip, st, tt, pt, d, ta, o, letter, pin, x in _examples(examples):
        if chip in misfit:
            continue
        tables[chip] = st
        key = (tt, pt, d, o)
        lists.setdefault((key, chip, ta), set()).add((letter, pin))
        if x is not None:
            sigs = [af for (L, p, _), af in st[ta]["pins"].items() if (L, p) == (letter, pin)]
            v = votes.setdefault(pt, {"af": 0, "instance": 0, "all": 0})
            v["all"] += 1
            v["af"] += x in sigs and x is not None
            v["instance"] += _number(st[ta]["name"]) == x
    by_key = {}
    for (key, chip, ta), listed in lists.items():
        by_key.setdefault(key, []).append((chip, ta, listed))
    out, unexplained = {}, 0
    for key, cases in by_key.items():
        pins_of = [(chip, ta, listed, _pins_by_signal(tables[chip][ta])) for chip, ta, listed in cases]
        every = set().union(*(set(ps) for *_, ps in pins_of))
        cand = {s for s in every
                if all(ps[s] & listed for _, _, listed, ps in pins_of if s in ps)
                and len({chip for chip, _, _, ps in pins_of if s in ps}) >= EXAMPLES}
        if cand:
            out[key] = cand
        for chip, ta, listed, ps in pins_of:
            unexplained += len(listed - set().union(*(ps[s] for s in cand if s in ps)))
    at = {pt: w for pt, v in votes.items() for w in ("af", "instance") if v[w] >= AT_AGREE * v["all"]}
    # A timer output's signals do not depend on the GPIO class it drives: where every GPIO class learned for the
    # same (timer class, direction, output) agrees, that set is used for a GPIO class no example shows.
    by_port = {}
    for (tt, pt, d, o), sigs in out.items():
        by_port.setdefault((tt, d, o), []).append(frozenset(sigs))
    any_port = {k: set(v[0]) for k, v in by_port.items() if len(set(v)) == 1}
    return {"signals": out, "any_port": any_port, "at": at, "unexplained": unexplained, "keys": len(by_key),
            "misfit": sorted(misfit)}


def _pins_by_signal(table_entry) -> dict:
    out = {}
    for (L, p, s) in table_entry["pins"]:
        out.setdefault(s, set()).add((L, p))
    return out


_MODELS = {}


def model_for(known) -> dict:
    """learn() over the example chips behind svdrepl.learn's known blocks (each carries its repl and SVD path)."""
    if id(known) not in _MODELS:
        import svdrepl as G
        chips = {}
        for k in known:
            if k.get("repl_path") and k.get("svd_path"):
                chips.setdefault(k["chip"], (k["repl_path"], k["svd_path"]))
        ex = [(c, G.read_svd(s)["name"] or "", G.read_repl(r)) for c, (r, s) in sorted(chips.items())]
        _MODELS[id(known)] = (known, learn(ex))
    return _MODELS[id(known)][1]


def links(gen: dict, device: str, model: dict) -> list:
    """Timer <-> pin links for a generated chip from its ST pin table, as the model learned them. Replaces any
    link between a timer and a port block. Notes say what was wired."""
    st = st_pins(device)
    if not st or not model["signals"]:
        return []
    ports = {}
    for n, g in gen.items():
        L = _port_letter(st, g.get("addr"))
        if L:
            ports[L] = n
    notes, made, no_af = [], 0, set()
    for n, g in gen.items():
        e = st.get(g.get("addr"))
        if not e or n in ports.values():
            continue
        by_sig = _pins_by_signal(e)
        port_types = {gen[pn]["type"] for pn in ports.values()}
        keys = dict(model["signals"])
        for (tt, d, o), sigs in model.get("any_port", {}).items():
            for pt in port_types:
                keys.setdefault((tt, pt, d, o), sigs)
        at = {pt: model["at"].get(pt) or CLASS_AT.get(pt) for pt in port_types}
        for (tt, pt, d, o), sigs in keys.items():
            if tt != g["type"] or not at.get(pt):
                continue
            for s in sorted(sigs & set(by_sig)):
                for L, p in sorted(by_sig[s]):
                    port = ports.get(L)
                    if not port or gen[port]["type"] != pt:
                        continue
                    if d == "out":
                        x = e["pins"][(L, p, s)] if at[pt] == "af" else _number(e["name"])
                        if x is None:            # ST's table gives this pin no AF number: no link to write
                            no_af.add(f"P{L}{p} {s}")
                            continue
                        link, owner = (o, f"{port}#{p}", [x]), g
                    else:
                        link, owner = (str(p), n, [int(o)]), gen[port]
                    if link not in owner.setdefault("pinlinks", []):
                        owner["pinlinks"].append(link)
                        made += 1
    if made:
        timers = {n for n, g in gen.items() if g.get("pinlinks") and n not in ports.values()}
        for n, g in gen.items():                  # the copied links between timers and ports give way
            if n in timers:
                g["links"] = [l for l in g.get("links", []) if l[1].partition("#")[0] not in ports.values()]
            elif n in ports.values():
                g["links"] = [l for l in g.get("links", []) if l[1] not in timers]
        for g in gen.values():
            g["links"] = g.get("links", []) + g.pop("pinlinks", [])
        notes.append(f"timer <-> pin links: {made}, from ST's pin table (signals per output learned from the examples)")
    if no_af:
        notes.append("timer -> pin links not written, ST's table gives no AF number: " + ", ".join(sorted(no_af)))
    return notes
