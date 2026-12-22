"""DC currents of a solved operating point, and a test of the operating point itself.

ngspice's `op` gives node voltages and the current through each voltage source; it gives no current for
a resistor, a diode or a transistor terminal. This works them out from what was solved:

- a resistor's current is Ohm's law on its two node voltages (pin 1 to pin 2);
- a voltage source's is its branch current; a capacitor carries none at DC;
- every other current (a diode, an LED, an inductor, a transistor terminal, a subcircuit pin) is the one
  unknown left at some node once the others are known, so Kirchhoff's current law gives it.

Where every current at a node is known by the first two rules, the law is not needed to find one, so it
tests the result instead: the currents must add up to zero. A node that does not (`kcl_failed`) means the
numbers are not of the circuit that was solved (a value read differently, a node merged, a run that did
not converge), and no check built on them can pass.

Nothing here imports KiCad or the package: it works on parsed netlist elements and ngspice's vectors, so
it is tested against ngspice on netlists written by hand.
"""
from __future__ import annotations

import math
import re

GROUND = "0"
KCL_ABS_A = 1e-9        # A: ngspice's rshunt (1e12 Ω) and gmin leak this much per node at most
KCL_REL = 1e-6          # of the largest current at the node: the solver's relative tolerance
_SCALE = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "meg": 1e6, "g": 1e9,
          "t": 1e12, "mil": 25.4e-6}
_TOKEN = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?(meg|mil|[fpnumkgt])?[a-z]*$", re.I)
# terminals per element letter (SPICE); X: every token but the last (the subcircuit name)
_PINS = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "D": 2, "B": 2, "F": 2, "H": 2, "Q": 3, "J": 3,
         "M": 4, "E": 2, "G": 2, "S": 2, "W": 2}


def token_value(tok) -> float | None:
    """A SPICE number as ngspice reads it (M is milli, Meg mega; no RKM); None if it is not one."""
    t = str(tok or "").strip()
    if not _TOKEN.match(t):
        return None
    lead = re.match(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?", t, re.I).group(0)
    m = _TOKEN.match(t)
    return float(lead) * _SCALE.get((m.group(1) or "").lower(), 1.0)


def elements(lines: list[str]) -> list[tuple[str, str, list[str], str]]:
    """(name, letter, terminal nodes, rest) per element line of a netlist; E and G count only their output
    pair (their control pair draws no current), F and H likewise."""
    out = []
    for ln in lines:
        t = ln.split()
        if not t or ln.lstrip().startswith(("*", ".", "+")):
            continue
        k = t[0][0].upper()
        if k == "X":
            nodes = [x for x in t[1:-1] if "=" not in x]
            out.append((t[0], k, nodes, t[-1]))
        elif k in _PINS:
            n = _PINS[k]
            out.append((t[0], k, t[1:1 + n], " ".join(t[1 + n:])))
    return out


def _dc_source(rest: str) -> float | None:
    """A current source's DC value: 'DC 1m', '1m', 'dc 2.5e-3 ac 1'."""
    t = rest.split()
    if t and t[0].lower() == "dc" and len(t) > 1:
        return token_value(t[1])
    return token_value(t[0]) if t else None


def solve(elems, volts: dict, branch: dict) -> dict:
    """{currents {element: A from its first terminal to its second (2-terminal) or [A into each terminal]},
    how {element: 'ohm' | 'source' | 'kcl' | 'none'}, kcl {node: residual A} where every current was known
    without the law, kcl_failed [{node, residual_a, largest_a}], unknown [elements whose current no rule
    gives]}.  volts: {node: V} (node names lower case, ground '0'); branch: {source name lower: A} as
    ngspice names them (v1#branch -> 'v1'), positive into the source's first terminal."""
    v = {str(k).lower(): x for k, x in volts.items()}
    v[GROUND] = 0.0
    # into[e] = [current INTO the element at each terminal]; None where not yet known
    into, how = {}, {}
    for name, k, nodes, rest in elems:
        nd = [n.lower() for n in nodes]
        cur = [None] * len(nd)
        if k == "R" and len(nd) == 2 and nd[0] in v and nd[1] in v:
            r = token_value(rest.split()[0]) if rest else None
            if r:
                i = (v[nd[0]] - v[nd[1]]) / r
                cur, how[name] = [i, -i], "ohm"
        elif k == "C":
            cur, how[name] = [0.0] * len(nd), "source"
        elif k == "V" and name.lower() in branch:
            i = branch[name.lower()]
            cur, how[name] = [i, -i], "source"
        elif k == "I":
            i = _dc_source(rest)
            if i is not None:                    # SPICE: positive current flows n+ -> through the source -> n-
                cur, how[name] = [i, -i], "source"
        into[name] = (nd, cur)
    measured = {name for name in how}            # known without Kirchhoff: these test the result
    # Kirchhoff: a node with one unknown terminal current gives it; an element with one unknown terminal
    # gets minus the sum of its others (charge does not build up inside a part)
    changed = True
    while changed:
        changed = False
        at: dict = {}
        for name, (nd, cur) in into.items():
            for j, n in enumerate(nd):
                at.setdefault(n, []).append((name, j))
        for n, terms in at.items():
            if n == GROUND:
                continue
            gaps = [(e, j) for e, j in terms if into[e][1][j] is None]
            if len(gaps) == 1:
                e, j = gaps[0]
                into[e][1][j] = -sum(into[x][1][y] for x, y in terms if (x, y) != (e, j))
                how.setdefault(e, "kcl")
                changed = True
        for name, (nd, cur) in into.items():
            gaps = [j for j, c in enumerate(cur) if c is None]
            if len(gaps) == 1 and len(cur) > 1:
                cur[gaps[0]] = -sum(c for c in cur if c is not None)
                how.setdefault(name, "kcl")
                changed = True
    at = {}
    for name, (nd, cur) in into.items():
        for j, n in enumerate(nd):
            at.setdefault(n, []).append((name, j))
    kcl, failed = {}, []
    for n, terms in sorted(at.items()):
        if n == GROUND or not all(e in measured for e, _ in terms):
            continue
        cs = [into[e][1][j] for e, j in terms]
        res = sum(cs)
        big = max((abs(c) for c in cs), default=0.0)
        kcl[n] = res
        if abs(res) > KCL_ABS_A + KCL_REL * big:
            failed.append({"node": n, "residual_a": res, "largest_a": big})
    currents, unknown = {}, []
    for name, (nd, cur) in into.items():
        if any(c is None for c in cur):
            unknown.append(name)
            how[name] = "none"
            continue
        currents[name] = cur[0] if len(cur) == 2 else list(cur)
    return {"currents": currents, "how": how, "kcl": kcl, "kcl_failed": failed, "unknown": sorted(unknown)}


def from_vectors(vecs: dict) -> tuple[dict, dict]:
    """({node: V}, {source: A}) from simulate's op vectors ({name: {'re': [x]}})."""
    volts, branch = {}, {}
    for k, val in vecs.items():
        x = (val.get("re") or [None])[0]
        if x is None or not math.isfinite(x):
            continue
        name = str(k).lower()
        if name.endswith("#branch"):
            branch[name[:-len("#branch")]] = x
        else:
            volts[re.sub(r"^v\((.*)\)$", r"\1", name)] = x
    return volts, branch
