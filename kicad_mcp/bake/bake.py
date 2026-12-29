"""A circuit baked into blocks, by a plain loop: everything in one block first, then a list of changes is tried, each kept only if
the model, run and measured, got faster and stayed within the error asked for.

    baked = bake(lines, watch, probe, runner)       # baked.model runs in data/bake/BakedCircuit; baked.path says what was tried

What it knows is the equations (equations.py). Which parts belong together, what they remember and how finely time has to be
followed, it finds out: a cut goes through a net where little of what the parts beyond do comes back, measured on the equations;
the time a block costs and the error a change makes are measured by running it. It knows no kind of circuit. Shortcuts for known ones
may be passed in as `hints` (known.py has some): they only choose what is tried, and in which order."""
from __future__ import annotations

import hashlib
import json
import math
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

from .equations import Block, Circuit, NotBaked, names_in, read

FLOORS = (1e-7, 3e-7, 1e-6)     # shortest steps tried: what is over sooner is not followed, only its end
WORTH = 0.9                     # a change has to bring the cost below this share of what it was
STILL = 0.01                    # V or A in a slice
PROVEN = 2                      # times the limits: how far the finished model may be off on inputs that nothing was chosen by
TOLS = (1e-3, 1e-4, 1e-5)       # the solver's error in a step, V: the first one that is close enough, held against the last one
LATE = 0.01                     # of a slice: how far a cut may move an edge in time, for blocks see each other a round late
MOST_WORK = 2e9                 # operations of one run of a model, 5 to 20 ns each: past it the model is taken for one that doesn't settle
CORE = Path(__file__).resolve().parents[1] / "data" / "bake" / "BakedCircuit.cs"


@dataclass
class Limits:
    volts: float = 5e-3         # how far a change may take a watched voltage from the one-block model
    amps: float = 3e-3
    fast: float = 0.05          # wall seconds a simulated second may take: below it, nothing more is tried
    tries: int = 40             # changes tried at most
    seconds: float = 20.0       # and wall time for them


@dataclass
class Baked:
    model: dict
    save: list                  # [block, unknown] of each watched vector, in the order of `watch`
    watch: list
    inputs: list
    path: list = field(default_factory=list)        # what was tried, kept and why, a line each
    blocks: list = field(default_factory=list)      # per block: its parts, unknowns, what it stores, ports
    cost: float = 0.0           # wall seconds a simulated second takes in the probe, on this machine
    error: dict = field(default_factory=dict)       # against the one-block model
    notes: list = field(default_factory=list)
    seconds: float = 0.0        # the baking itself took


def fingerprint(lines: list, watch: list, *more) -> str:
    """Which circuit, values and solver a baked model is for: any change of them is another model."""
    h = hashlib.sha256(CORE.read_bytes() + (Path(__file__).parent / "equations.py").read_bytes() + Path(__file__).read_bytes())
    h.update(json.dumps([lines, sorted(watch), *more], sort_keys=True, default=str).encode())
    return h.hexdigest()[:24]


# ----------------------------------------------------------------------------- cutting
def pieces(elements: list, cuts: frozenset) -> list:
    """The elements in groups that share a node, a branch or a formula's reference, with the nets in `cuts` taken as open ends.
    Elements with nothing but cut nets at their ends come in groups of their own."""
    parent: dict = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for e in elements:
        me = ("e", e.name)
        for x in [("v", e.a), ("v", e.b), *names_in(e.f)]:
            if x[1] == "0" or x[0] == "u" or (x[0] == "v" and x[1] in cuts):
                continue
            parent[find(x)] = find(me)
        if e.kind in "vl":
            parent[find(("i", e.name))] = find(me)
    groups: dict = {}
    for e in elements:
        groups.setdefault(find(("e", e.name)), []).append(e)
    return list(groups.values())


def _pull(block: Block, net: str, step: float) -> float:
    """The conductance a block shows at one of its ports, seen over `step`: the middle one of what its parts can make of it."""
    n, at = block.n, block.at["i", f"@{net}"]
    col = block.var["v", net]
    out = []
    for m, far in block.probe(col, step):
        a = [[m.get((r, c), 0.0) for c in range(n)] + [-far.get(r, 0.0)] for r in range(n)]
        for k in range(n):
            best = max(range(k, n), key=lambda r: abs(a[r][k]))
            if abs(a[best][k]) < 1e-30:
                break
            a[k], a[best] = a[best], a[k]
            for r in range(n):
                if r != k and a[r][k]:
                    q = a[r][k] / a[k][k]
                    a[r] = [x - q * y for x, y in zip(a[r], a[k])]
        else:
            out.append(abs(a[at][n] / a[at][at]))
    return sorted(out)[len(out) // 2] if out else 0.0


@dataclass
class Plan:
    """A way to cut the circuit: the nets, and what follows from them."""
    cuts: frozenset
    groups: list                # elements
    owner: dict                 # net -> group that holds its voltage
    back: dict                  # net -> how much of what the others do there comes back (share)


def plan(ck: Circuit, cuts: frozenset, step: float) -> Plan:
    groups = pieces(ck.elements, cuts)
    ends = [{x for e in g for x in (e.a, e.b, *(n for k, n in names_in(e.f) if k == "v"))} & cuts for g in groups]
    real = [i for i, g in enumerate(groups) if any({e.a, e.b} - cuts - {"0"} or e.kind in "vl" for e in g)]
    owner, back = {}, {}
    for net in sorted(cuts):
        pulls = {i: _pull(Block(groups[i], sorted(ends[i]), []), net, step) for i in real if net in ends[i]}
        if not pulls:
            raise NotBaked(net, "nothing holds this net")
        owner[net] = max(pulls, key=pulls.get)
        rest = sum(g for i, g in pulls.items() if i != owner[net])
        back[net] = rest / pulls[owner[net]] if pulls[owner[net]] else math.inf
    for i, g in enumerate(groups):              # what lies straight on cut nets goes to a net's holder
        if i not in real:
            net = sorted(ends[i])[0] if ends[i] else None
            if net:
                groups[owner[net]] += g
                g.clear()
    keep = [i for i, g in enumerate(groups) if g]
    return Plan(cuts, [groups[i] for i in keep], {n: keep.index(o) for n, o in owner.items()}, back)


def build(ck: Circuit, p: Plan, tol: float, floors: list, watch: list) -> tuple[list, dict, list]:
    """(blocks, the model as the solver's loader takes it, where each watched vector is: [block, unknown])."""
    ix = {n: i for i, n in enumerate(ck.inputs)}
    blocks = []
    for i, g in enumerate(p.groups):
        ends = {x for e in g for x in (e.a, e.b, *(n for k, n in names_in(e.f) if k == "v"))} & p.cuts
        mine = sorted(n for n in ends if p.owner[n] == i)
        blocks.append(Block(g, sorted(ends - set(mine)), mine, tol, floors[i]))
    links = []
    for i, b in enumerate(blocks):
        for j, net in enumerate(b.ports):
            o = p.owner[net]
            links.append((i, j, o, blocks[o].at["v", net], 0, tol / 5))
            links.append((o, len(blocks[o].ports) + blocks[o].feeds.index(net), i, b.at["i", f"@{net}"], 1, tol / 50))
    links.sort()
    model = {"blocks": [b.arrays(ix) for b in blocks], "nIn": len(ck.inputs), "lkToBlock": [x[0] for x in links],
             "lkToPort": [x[1] for x in links], "lkFromBlock": [x[2] for x in links], "lkFromVar": [x[3] for x in links],
             "lkCurrent": [x[4] for x in links], "lkTol": [x[5] for x in links], "noLeaps": 0}
    save = where(blocks, watch)
    for i, b in enumerate(model["blocks"]):
        read = {k for j, k in save if j == i} | {x[3] for x in links if x[2] == i}
        b["seen"] = [int(k in read) for k in range(b["n"])]
    return blocks, model, save


def where(blocks: list, watch: list) -> list:
    out = []
    for w in watch:
        key = ("v" if w[0] == "v" else "i", w[2:-1].lower())
        at = next(([i, b.at[key]] for i, b in enumerate(blocks) if key in b.at), None)
        if at is None:
            raise NotBaked(w, "nothing in the circuit has this value")
        out.append(at)
    return out


# ----------------------------------------------------------------------------- trying it
@dataclass
class Probe:
    """What a model is tried on: levels at the start and changes of its inputs, [slice, input, level] or [slice, input, hz, duty]."""
    start: dict
    changes: list
    slice_s: float
    slices: int


def random_probe(ranges: dict, slice_s: float, slices: int = 60, seed: int = 0, start: dict | None = None) -> Probe:
    """Random inputs within `ranges`: input -> {"levels": (low, high)} (anywhere between), {"states": [..]} (one of them), or
    {"pwm": [hz, ..]} beside either: also a PWM of one of these frequencies, of any duty. Every other change is of a level, and all
    levels get their turn before one comes again: a board has few (its supply, its sticks) among many pins."""
    rng = random.Random(seed)
    first = {n: (rng.choice(r["states"]) if "states" in r else rng.uniform(*r["levels"])) for n, r in ranges.items()}
    first.update(start or {})
    changes, names = [], sorted(ranges)
    pwms = [n for n in names if ranges[n].get("pwm")]
    turns = [[n for n in names if "levels" in ranges[n]], [n for n in names if "states" in ranges[n]]]
    for group in turns:
        rng.shuffle(group)
    turns = [g for g in turns if g]
    k = 0
    for s in range(2, slices, 3) if names else ():
        if pwms and rng.random() < 0.25:
            n = rng.choice(pwms)
        else:
            group = turns[k % len(turns)]
            n = group[k // len(turns) % len(group)]
            k += 1
        r = ranges[n]
        if r.get("pwm") and rng.random() < 0.8:
            changes.append([s, n, float(rng.choice(r["pwm"])), round(rng.uniform(0.02, 0.98), 4)])
        else:
            changes.append([s, n, rng.choice(r["states"]) if "states" in r else rng.uniform(*r["levels"])])
    return Probe(first, changes, slice_s, slices)


def tried(model: dict, save: list, ck: Circuit, probe: Probe, runner, leaps: bool = True, most_s: float = 30.0, most: float = MOST_WORK) -> dict:
    ix = {n: i for i, n in enumerate(ck.inputs)}
    r = runner({"model": model, "start": [probe.start.get(n, 0.0) for n in ck.inputs], "slice": probe.slice_s, "n": probe.slices,
                "changes": [[c[0], ix[c[1]], *c[2:]] for c in probe.changes], "save": save, "leaps": leaps, "most": most, "most_s": most_s})
    if r.get("error"):
        raise NotBaked("the circuit", f"the solver stopped: {r['error']}"[:300])
    r["good"] = r["started"] and not r["failed"]
    return r


def distance(a: list, b: list, watch: list, late: float = 0.0) -> dict:
    """The largest difference of two runs' rows ([last, min, max, mean] for each watched vector in each slice), for voltages and
    for currents: {"v": (size, vector, slice), "i": ...}. The means of slices are compared, and the values at their ends where the
    vector holds still by then: of one that a PWM shakes, the end is any point of its period. late: the share of a slice by which a
    move may come earlier or later without counting."""
    worst = {"v": (0.0, "", 0), "i": (0.0, "", 0)}
    for s, (x, y) in enumerate(zip(a, b)):
        for w, p, q in zip(watch, x, y):
            d = max(abs(p[3] - q[3]) - late * (max(p[2], q[2]) - min(p[1], q[1])), 0.0)
            if max(p[2] - p[1], q[2] - q[1]) < STILL:
                d = max(d, abs(p[0] - q[0]))
            if not d <= worst[w[0]][0]:
                worst[w[0]] = (d, w, s)
    return worst


def peaks(a: list, b: list, watch: list) -> dict:
    """As distance(), of the slices' lowest and highest values. A slice reaches from where the one before it ended."""
    worst = {"v": (0.0, "", 0), "i": (0.0, "", 0)}
    for s in range(1, min(len(a), len(b))):
        for w, p, q, p0, q0 in zip(watch, a[s], b[s], a[s - 1], b[s - 1]):
            d = max(abs(min(p[1], p0[0]) - min(q[1], q0[0])), abs(max(p[2], p0[0]) - max(q[2], q0[0])))
            if d > worst[w[0]][0]:
                worst[w[0]] = (d, w, s)
    return worst


# ----------------------------------------------------------------------------- the loop
def bake(lines: list, watch: list, probe: Probe, runner, limits: Limits | None = None, hints=None,
         steady: list | None = None, proof: list | None = None) -> Baked:
    """watch: the vectors that have to stay right, "v(node)" or "i(source)". runner: runs a model on a probe (data/bake/runner.mjs).
    steady: probes with a PWM that runs on, for the leaps over its periods: they are used only if these come out right.
    proof: probes with other inputs, on which the model has to stay near the uncut one too: a cut can settle in one state and not in
    another; the last changes are taken back until it does."""
    t0, limits, path = time.monotonic(), limits or Limits(), []
    ck = read(lines)
    step = probe.slice_s
    now = Plan(frozenset(), pieces(ck.elements, frozenset()), {}, {})
    floors = [FLOORS[0]] * len(now.groups)

    def far(m: dict, sv: list, p: Probe, want: list, most: float = MOST_WORK, late: float = LATE) -> tuple[dict, dict]:
        """A model's run of a probe, and how far that is from `want`."""
        r = tried(m, sv, ck, p, runner, most=most)
        return r, distance(r["rows"], want, watch, late) if r["good"] else {"v": (math.inf, "", 0), "i": (math.inf, "", 0)}

    def within(off: dict, times: float = 1.0) -> bool:
        return off["v"][0] <= times * limits.volts and off["i"][0] <= times * limits.amps

    def proven(m: dict, sv: list) -> tuple[bool, dict]:
        """How far a model is off on the other inputs, at most."""
        off = {"v": (0.0, "", 0), "i": (0.0, "", 0)}
        for p, w, most in others:
            off = {k: max(off[k], x, key=lambda x: x[0]) for k, x in far(m, sv, p, w, most)[1].items()}
        return within(off, PROVEN), off
    # what the others are held against: one block, the finest steps, every period of a PWM followed
    _, *finest = build(ck, now, TOLS[-1], floors, watch)
    exact = tried(*finest, ck, probe, runner, leaps=False)
    if not exact["good"]:
        raise NotBaked("the circuit", "its equations could not be solved" + (" at the start" if not exact["started"] else ""))
    others = [(p, r["rows"], 3 * r["work"] + 1e7) for p in proof or [] if (r := tried(*finest, ck, p, runner, leaps=False))["good"]]
    rows, span = exact["rows"], probe.slices * probe.slice_s
    for tol in TOLS:
        blocks, model, save = build(ck, now, tol, floors, watch)
        base, error = far(model, save, probe, rows, late=0.0)
        if base["good"] and within(error) and proven(model, save)[0]:
            break
    if not base["good"]:
        raise NotBaked("the circuit", "its equations could not be solved with longer steps")

    def cost(r: dict) -> float:
        return r["wall"] / span
    best, count, work = cost(base), 0, base["work"]
    before: list = []               # the model as it was before each change that was kept
    path.append({"tried": "nothing cut: one block for all that is connected", "kept": True, "cost": best, "blocks": len(blocks), "unknowns": max(b.n for b in blocks),
                 "volts": error["v"][0], "amps": error["i"][0], "why": f"the start: steps with an error of {tol:g} V; this and every change are compared with {TOLS[-1]:g} V"})

    def attempt(what: str, p: Plan, fl: list, extra: str = "") -> bool:
        nonlocal now, floors, blocks, model, save, best, error, count, work
        count += 1
        try:
            bl, mo, sv = build(ck, p, tol, fl, watch)
        except NotBaked as e:
            path.append({"tried": what, "kept": False, "why": str(e)})
            return False
        r, off = far(mo, sv, probe, rows, 3 * work + 1e7)               # one that needs more doesn't settle, or isn't worth it
        row = {"tried": what, "cost": cost(r), "blocks": len(bl)}
        if r["good"]:
            row |= {"volts": off["v"][0], "amps": off["i"][0]}
        if not r["good"]:
            why = "slower, or the pieces don't settle together"
        elif not within(off):
            w = off["v"] if off["v"][0] > limits.volts else off["i"]
            why = f"{w[1]} moves by {w[0]:.2g} {'V' if w[1][0] == 'v' else 'A'} in slice {w[2]}: too far"
        elif cost(r) > WORTH * best:
            why = "no faster"
        else:
            before.append((now, floors, blocks, model, save, best, error, work))
            now, floors, blocks, model, save, best, error, work = p, fl, bl, mo, sv, cost(r), off, r["work"]
            path.append({**row, "kept": True, "why": f"faster, and within the error asked for{extra}"})
            return True
        path.append({**row, "kept": False, "why": why})
        return False

    def over() -> str:
        if best <= limits.fast:
            return f"fast enough: {best:.3g} s of computing for a second"
        if count >= limits.tries:
            return f"{limits.tries} changes tried"
        if time.monotonic() - t0 > limits.seconds:
            return f"{limits.seconds:g} s spent"
        return ""
    # cuts: the nets with most parts on them, the ones that give least back first
    many: dict = {}
    for e in ck.elements:
        for n in {e.a, e.b} - {"0"}:
            many[n] = many.get(n, 0) + 1
    back = {}
    for n in sorted(many, key=lambda n: -many[n])[:12]:
        if many[n] >= 3:
            try:
                p = plan(ck, frozenset({n}), step)
            except NotBaked:
                continue
            size = [len({x for e in g for x in (e.a, e.b)}) for g in p.groups]
            if len(p.groups) > len(now.groups):
                back[n] = (p.back[n], sum(k * k for k in size))        # what comes back; roughly the work left in a step
    todo = [("cut", n) for n in sorted(back, key=lambda n: (back[n][0] > 0.1, back[n][1]))]
    if hints:
        todo = hints(ck, todo)
    todo += [("floor", f) for f in FLOORS[1:]]
    while todo and not over():
        kind, what = todo.pop(0)
        if kind == "cut":
            if back.get(what, (0,))[0] > 0.5:         # further apart than together
                path.append({"tried": f"cut at {what}", "kept": False, "why": f"{back[what][0]:.0%} of what happens beyond it comes back"})
                continue
            try:
                p = plan(ck, now.cuts | {what}, step)
            except NotBaked as e:
                path.append({"tried": f"cut at {what}", "kept": False, "why": str(e)})
                continue
            attempt(f"cut at {what}", p, [FLOORS[0]] * len(p.groups), f"; {p.back[what]:.2%} comes back there")
        else:
            attempt(f"nothing followed that is over in {what * 1e9:g} ns", now, [what] * len(now.groups))
    while others and before:
        fine, off = proven(model, save)
        path.append({"tried": f"{len(others)} runs with other inputs, {len(blocks)} blocks", "kept": fine, "volts": off["v"][0], "amps": off["i"][0],
                     "why": "still close" if fine else "too far: the last change is taken back"})
        if fine:
            break
        now, floors, blocks, model, save, best, error, work = before.pop()
    path.append({"tried": "", "kept": True, "why": "stopped: " + (over() or "nothing left to try"), "cost": best, "blocks": len(blocks)})
    for p in steady or []:
        leapt = tried(model, save, ck, p, runner)
        near = tried(model, save, ck, p, runner, leaps=False, most_s=limits.seconds)
        n = min(len(leapt["rows"]), len(near["rows"]))
        off = distance(leapt["rows"][:n], near["rows"][:n], watch)
        fine = leapt["good"] and n > 1 and within(off)
        span = max(n, 1) * p.slice_s
        path.append({"tried": f"leaps over a PWM's periods, {n} slices of one that runs on", "kept": fine, "cost": leapt["wall"] / span,
                     "volts": off["v"][0], "amps": off["i"][0],
                     "why": f"against every period followed, which takes {near['wall'] / span:.3g} s for a second" if fine else
                     "too far from every period followed: this circuit's are all followed"})
        if not fine:
            model["noLeaps"] = 1
            break
    out = Baked(model, save, list(watch), list(ck.inputs), path, cost=best, error=error, notes=list(ck.notes))
    out.blocks = [{"parts": sorted({e.name.split(".")[0] for e in b.elements}), "unknowns": b.n, "ports": b.ports, "holds": b.feeds,
                   "inputs": b.inputs, "stores": b.stores(), "floor": b.floor} for b in blocks]
    out.seconds = time.monotonic() - t0
    return out
