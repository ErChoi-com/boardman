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
RSHUNT = 1e12           # Ω: check_voltages' .options rshunt, from every node to ground: |V|/RSHUNT leaks there
_SCALE = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "meg": 1e6, "g": 1e9,
          "t": 1e12, "mil": 25.4e-6}
_TOKEN = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?(meg|mil|[fpnumkgt])?[a-z]*$", re.I)
# terminals per element letter (SPICE); X: every token before the subcircuit name.  M: 4 (drain gate
# source bulk), or 3 for ngspice's VDMOS (drain gate source model), told apart by the 5th token naming a model
_PINS = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "D": 2, "B": 2, "F": 2, "H": 2, "Q": 3, "J": 3,
         "M": 4, "E": 2, "G": 2, "S": 2, "W": 2}
_BRANCH = "VLEFH"       # elements ngspice reports a branch current for (positive into the first terminal)


def token_value(tok) -> float | None:
    """A SPICE number as ngspice reads it (M is milli, Meg mega; no RKM); None if it is not one."""
    t = str(tok or "").strip()
    if not _TOKEN.match(t):
        return None
    lead = re.match(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?", t, re.I).group(0)
    m = _TOKEN.match(t)
    return float(lead) * _SCALE.get((m.group(1) or "").lower(), 1.0)


def elements(lines: list[str]) -> list[tuple[str, str, list[str], str]]:
    """(name, letter, terminal nodes, rest) per top-level element line of a netlist (a .subckt body is
    skipped: its elements are not the circuit's own); E and G count only their output pair (their control
    pair draws no current), F and H likewise.  X: the nodes are the tokens before the subcircuit's name,
    which is the last token that is not a 'name=value' parameter; A (a code model) likewise, before its model."""
    vdmos = {ln.split()[1].lower() for ln in lines if len(ln.split()) > 2 and ln.split()[0].lower() == ".model"
             and ln.split()[2].lower().startswith("vdmos")}
    out, depth = [], 0
    for ln in lines:
        t = ln.split()
        if not t:
            continue
        head = t[0].lower()
        if head == ".subckt":
            depth += 1
            continue
        if head == ".ends":
            depth = max(depth - 1, 0)
            continue
        if depth or ln.lstrip().startswith(("*", ".", "+")):
            continue
        k = t[0][0].upper()
        if k == "X":
            pos = [x for x in t[1:] if "=" not in x]
            out.append((t[0], k, pos[:-1], pos[-1] if pos else ""))
        elif k == "A":          # a code model, as KiCad writes a potentiometer: '%vd(a b)' and '[a b]' only group its nodes
            pos = re.sub(r"%\w+|[\[\](),~]", " ", " ".join(t[1:])).split()
            out.append((t[0], k, pos[:-1], pos[-1] if pos else ""))
        elif k in _PINS:
            n = 3 if k == "M" and len(t) > 4 and t[4].lower() in vdmos else _PINS[k]
            out.append((t[0], k, t[1:1 + n], " ".join(t[1 + n:])))
    return out


def _dc_source(rest: str) -> float | None:
    """A current source's DC value: 'DC 1m', '1m', 'dc 2.5e-3 ac 1'."""
    t = rest.split()
    if t and t[0].lower() == "dc" and len(t) > 1:
        return token_value(t[1])
    return token_value(t[0]) if t else None


def solve(elems, volts: dict, branch: dict) -> dict:
    """{currents {element: A from its first terminal to its second (2-terminal), [A into each terminal], or
    {node: A into the part} when terminals share a node},
    how {element: 'ohm' | 'source' | 'kcl' | 'none'}, kcl {node: residual A} where every current was known
    without the law, kcl_failed [{node, residual_a, largest_a, limit_a}], unknown [elements whose current no
    rule gives]}.  volts: {node: V} (node names lower case, ground '0'); branch: {element name lower: A} as
    ngspice names them (v1#branch -> 'v1'), positive into the element's first terminal.

    Kirchhoff is used two ways: at a node with one unknown current, and inside a part with one unknown
    terminal (no charge builds up in it), but not inside a subcircuit (X) or code model (A), which may tie to ground inside
    (an op-amp macro-model's output stage does).  A part's terminals on one node count as one current there
    (a MOSFET's source tied to its bulk); a part with several terminals on one node gets a current per
    terminal only where each is known."""
    v = {str(k).lower(): x for k, x in volts.items()}
    v[GROUND] = 0.0
    # part -> {node: current INTO the part from that node, or None}; terminals on one node merged
    into, order, how = {}, {}, {}
    for name, k, nodes, rest in elems:
        nd = [n.lower() for n in nodes]
        order[name] = nd
        cur = dict.fromkeys(nd)
        if len(set(nd)) == 1:                    # both ends on one node: no current anywhere outside it
            cur, how[name] = {nd[0]: 0.0}, "source"
        elif k == "R" and len(nd) == 2 and nd[0] in v and nd[1] in v:
            r = token_value(rest.split()[0]) if rest else None
            if r:
                i = (v[nd[0]] - v[nd[1]]) / r
                cur, how[name] = {nd[0]: i, nd[1]: -i}, "ohm"
        elif k == "C":
            cur, how[name] = dict.fromkeys(nd, 0.0), "source"
        elif k in _BRANCH and len(nd) == 2 and name.lower() in branch:
            i = branch[name.lower()]
            cur, how[name] = {nd[0]: i, nd[1]: -i}, "source"
        elif k == "I" and len(nd) == 2:
            i = _dc_source(rest)
            if i is not None:                    # SPICE: positive current flows n+ -> through the source -> n-
                cur, how[name] = {nd[0]: i, nd[1]: -i}, "source"
        into[name] = (k, cur)
    measured = set(how)                          # known without Kirchhoff: these test the result

    def terms():
        at: dict = {}
        for name, (_, cur) in into.items():
            for n in cur:
                at.setdefault(n, []).append(name)
        return at
    at = terms()
    changed = True
    while changed:
        changed = False
        for n, parts in at.items():
            if n == GROUND:
                continue
            gaps = [e for e in parts if into[e][1][n] is None]
            if len(gaps) == 1:
                e = gaps[0]
                into[e][1][n] = -sum(into[x][1][n] for x in parts if x != e)
                how.setdefault(e, "kcl")
                changed = True
        for name, (k, cur) in into.items():
            gaps = [n for n, c in cur.items() if c is None]
            if k not in "XA" and len(gaps) == 1 and len(cur) > 1:
                cur[gaps[0]] = -sum(c for c in cur.values() if c is not None)
                how.setdefault(name, "kcl")
                changed = True
    kcl, failed = {}, []
    for n, parts in sorted(at.items()):
        if n == GROUND or not all(e in measured for e in parts):
            continue
        cs = [into[e][1][n] for e in parts]
        res = sum(cs)
        big = max((abs(c) for c in cs), default=0.0)
        limit = KCL_ABS_A + KCL_REL * big + abs(v.get(n, 0.0)) / RSHUNT
        kcl[n] = res
        if abs(res) > limit:
            failed.append({"node": n, "residual_a": res, "largest_a": big, "limit_a": limit})
    currents, unknown = {}, []
    for name, (k, cur) in into.items():
        nd = order[name]
        if any(c is None for c in cur.values()):
            unknown.append(name)
            how[name] = "none"
            continue
        if len(set(nd)) < len(nd):              # terminals sharing a node: one current per node, not per pin
            currents[name] = {n: cur[n] for n in dict.fromkeys(nd)}
        elif len(nd) == 2:
            currents[name] = cur[nd[0]]
        else:
            currents[name] = [cur[n] for n in nd]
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
