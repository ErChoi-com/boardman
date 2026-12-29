"""SPICE lines as equations, and the equations as the arrays data/bake/BakedCircuit.cs runs.

`read` takes the lines a co-simulation hands ngspice (R, C, L, V, I, B, F, D, M level 1, S and their .model lines) and gives a
Circuit: elements between nodes, each with what it does written as a formula. What it can't express raises NotBaked with the
part and the reason. `Block` sorts the equations of some elements: unknowns, the order of elimination, the formulas as tapes.
Nothing here knows a board, a firmware or a kind of circuit."""
from __future__ import annotations

import ast
import contextlib
import math
import random
import re
from dataclasses import dataclass, field

import numpy as np

VT = 0.025852                   # kT/q at 27 C, as ngspice's default temperature
SHUNT = 1e-9                    # from every node to ground: .options rshunt=1e9, which the co-simulation gives ngspice
SUFFIX = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
OPS = {"const": 0, "var": 1, "add": 2, "sub": 3, "mul": 4, "div": 5, "sqrt": 6, "diode": 7, "mos": 8, "room": 9,
       "exp": 10, "log": 11, "abs": 12, "min": 13, "max": 14}


class NotBaked(ValueError):
    """A part, or a line, these equations don't cover: (part, reason)."""

    def __init__(self, part: str, why: str):
        super().__init__(f"{part}: {why}")
        self.part, self.why = part, why


def number(text: str) -> float:
    m = re.fullmatch(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(meg|[tgkmunpf])?[a-z]*", text.strip().lower())
    if not m:
        raise ValueError(f"not a number: {text!r}")
    return float(m[1]) * SUFFIX.get(m[2] or "", 1.0)


# ----------------------------------------------------------------------------- formulas
# a formula is a tuple: ("const", v), ("v", node), ("i", branch), ("u", input), (operation, formula, ...), and for the two
# devices ("diode", formula, (is, n Vt, bv, ibv)), ("mos", vgs, vds, (threshold, kp, 1 or -1))
def const(v: float) -> tuple:
    return ("const", float(v))


def op(kind: str, *args) -> tuple:
    if all(a[0] == "const" for a in args):
        a = [x[1] for x in args]
        return const({"add": lambda: a[0] + a[1], "sub": lambda: a[0] - a[1], "mul": lambda: a[0] * a[1],
                      "div": lambda: a[0] / a[1], "sqrt": lambda: math.sqrt(a[0]), "exp": lambda: math.exp(a[0]),
                      "log": lambda: math.log(a[0]), "abs": lambda: abs(a[0]), "min": lambda: min(a), "max": lambda: max(a)}[kind]())
    if kind in ("add", "sub") and args[1] == const(0):
        return args[0]
    if kind == "add" and args[0] == const(0):
        return args[1]
    if kind in ("mul", "div") and args[1] == const(1):
        return args[0]
    if kind == "mul" and const(0) in args:
        return const(0)
    return (kind, *args)


def formula(text: str, part: str) -> tuple:
    """A B source's expression."""
    names: list = []

    def named(m):
        names.append((m[1].lower(), m[2].strip().lower()))
        return f"_{len(names) - 1}_"
    body = re.sub(r"\b([vi])\(\s*([^(),]+)\s*\)", named, text, flags=re.I).replace("^", "**")
    try:
        tree = ast.parse(body.strip().lower(), mode="eval").body
    except SyntaxError:
        raise NotBaked(part, f"its formula can't be read: {text[:80]}") from None

    def go(n) -> tuple:
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return const(n.value)
        if isinstance(n, ast.Name) and (m := re.fullmatch(r"_(\d+)_", n.id)):
            kind, name = names[int(m[1])]
            return (kind, name) if name != "0" else const(0)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return op("sub", const(0), go(n.operand))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.UAdd):
            return go(n.operand)
        if isinstance(n, ast.BinOp):
            if isinstance(n.op, ast.Pow) and isinstance(n.right, ast.Constant) and n.right.value in (2, 3):
                x = go(n.left)
                return op("mul", x, x) if n.right.value == 2 else op("mul", op("mul", x, x), x)
            k = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.Div: "div"}.get(type(n.op))
            if k:
                return op(k, go(n.left), go(n.right))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            f, args = n.func.id, [go(a) for a in n.args]
            f = "log" if f == "ln" else f
            if f in ("sqrt", "exp", "log", "abs") and len(args) == 1 or f in ("min", "max") and len(args) == 2:
                return op(f, *args)
        raise NotBaked(part, f"no equation for {ast.unparse(n)[:60]!r} in its formula")
    return go(tree)


def names_in(f: tuple) -> set:
    if f[0] in ("v", "i", "u"):
        return {f}
    return set().union(*(names_in(a) for a in f[1:] if isinstance(a, tuple) and a and isinstance(a[0], str)), set())


def degree(f: tuple) -> int:
    """0: it hangs on inputs only; 1: linear in voltages and currents for given inputs; 2: neither."""
    k = f[0]
    if k in ("const", "u"):
        return 0
    if k in ("v", "i"):
        return 1
    if k in ("diode", "mos"):
        return 2
    d = [degree(a) for a in f[1:]]
    if k in ("add", "sub"):
        return max(d)
    if k == "mul":
        return sum(d) if sum(d) < 2 else 2
    if k == "div":
        return d[0] if d[1] == 0 else 2
    return 0 if max(d) == 0 else 2


def replace(f: tuple, by: dict) -> tuple:
    if f in by:
        return by[f]
    if f[0] in ("const", "v", "i", "u"):
        return f
    if f[0] in ("diode", "mos"):
        return (f[0], *(replace(a, by) for a in f[1:-1]), f[-1])
    return op(f[0], *(replace(a, by) for a in f[1:]))


# ----------------------------------------------------------------------------- the circuit
@dataclass
class Element:
    """kind g: the current `f` from a to b. c: a capacitor of `value`. v: a - b = f, with a current of its own (named after it).
    l: an inductor of `value`, with a current of its own."""
    name: str
    kind: str
    a: str
    b: str
    f: tuple = ("const", 0.0)
    value: float = 0.0


@dataclass
class Circuit:
    elements: list = field(default_factory=list)
    inputs: list = field(default_factory=list)          # names of the sources that change, in order
    start: dict = field(default_factory=dict)           # input -> its level at the start
    switches: dict = field(default_factory=dict)        # input that works switches -> the levels at which they close and open
    notes: list = field(default_factory=list)           # what differs from the lines, in words

    def nodes(self) -> set:
        out = set()
        for e in self.elements:
            out |= {e.a, e.b} | {n for k, n in names_in(e.f) if k == "v"}
        return out - {"0"}


def _model(line: str) -> tuple:
    m = re.match(r"\.model\s+(\S+)\s+(\w+)\s*\((.*)\)", line, re.I)
    if not m:
        raise NotBaked(line[:40], "a .model line that can't be read")
    return m[1].lower(), m[2].lower(), {k.lower(): number(v) if re.match(r"[-+.\d]", v) else v
                                        for k, v in re.findall(r"(\w+)\s*=\s*(\S+)", m[3])}


def read(lines: list[str]) -> Circuit:
    ck = Circuit()
    models = {name: (kind, p) for name, kind, p in (_model(x) for x in lines if x.lower().startswith(".model"))}
    rows = [x.split() for x in lines if x and x[0] not in "*." and x.strip()]
    source: dict = {}               # a node a source to ground holds -> ("u", input) or a constant
    for w in rows:
        if w[0][0] in "vV" and w[2] == "0" and w[1] != "0":
            what = " ".join(w[3:]).lower()
            if what.startswith(("pulse", "pwl")):
                name = w[0].lower()
                ck.inputs.append(name)
                source[w[1].lower()] = ("u", name)
            else:
                source[w[1].lower()] = const(number(w[4] if w[3].lower() == "dc" else w[3]))
    by = {("v", n): f for n, f in source.items()}

    def v(node: str) -> tuple:
        node = node.lower()
        return const(0) if node == "0" else source.get(node, ("v", node))

    def across(a: str, b: str) -> tuple:
        return op("sub", v(a), v(b))

    def end(node: str) -> str:              # a node held by a source takes any current: ground to the others
        return "0" if node.lower() in source else node.lower()

    def model(w: list, at: int, kinds: tuple) -> dict:
        if len(w) <= at or w[at].lower() not in models:
            raise NotBaked(w[0], "no model given")
        kind, p = models[w[at].lower()]
        if kind not in kinds:
            raise NotBaked(w[0], f"no equation for a model of kind {kind}")
        return {**p, "kind": kind}
    for w in rows:
        name, k = w[0].lower(), w[0][0].lower()
        a, b = w[1].lower(), w[2].lower()
        add = ck.elements.append
        if k == "r":
            add(Element(name, "g", end(a), end(b), op("mul", across(a, b), const(1 / number(w[3])))))
        elif k == "c":
            if a in source and b in source:
                continue
            if (a in source and source[a][0] == "u") or (b in source and source[b][0] == "u"):
                raise NotBaked(w[0], "a capacitor straight on a source that steps")
            add(Element(name, "c", end(a), end(b), value=number(w[3])))
        elif k == "l":
            add(Element(name, "l", end(a), end(b), across(a, b), number(w[3])))
        elif k == "v":
            if b == "0" and a in source:
                continue
            add(Element(name, "v", end(a), end(b), op("sub", across(a, b), const(number(w[4] if w[3].lower() == "dc" else w[3])))))
        elif k == "i":
            add(Element(name, "g", end(a), end(b), const(number(w[4] if w[3].lower() == "dc" else w[3]))))
        elif k == "f":
            add(Element(name, "g", end(a), end(b), op("mul", ("i", w[3].lower()), const(number(w[4])))))
        elif k == "b":
            what, _, text = " ".join(w[3:]).partition("=")
            f = replace(formula(text, w[0]), by)
            if what.strip().lower() == "i":
                add(Element(name, "g", end(a), end(b), f))
            else:
                add(Element(name, "v", end(a), end(b), op("sub", across(a, b), f)))
        elif k == "d":
            m = model(w, 3, ("d",))
            nvt = m.get("n", 1.0) * VT
            inner, isat = f"{name}#", m.get("is", 1e-14)
            rs = m.get("rs", 0.0)
            pn = across(a, b)
            if rs:
                add(Element(f"{name}.rs", "g", end(a), inner, op("mul", op("sub", v(a), ("v", inner)), const(1 / rs))))
                pn = op("sub", ("v", inner), v(b))
            bv, ibv = m.get("bv", 0.0), m.get("ibv", 1e-3)
            add(Element(name, "g", inner if rs else end(a), end(b), ("diode", pn, (isat, nvt, bv, ibv))))
            if m.get("cjo") and not (not rs and a in source and b in source):
                add(Element(f"{name}.cj", "c", inner if rs else end(a), end(b), value=m["cjo"]))
        elif k == "m":
            m = model(w, 5, ("nmos", "pmos"))
            if m.get("level", 1) != 1:
                raise NotBaked(w[0], f"a level {m['level']:g} MOSFET: only level 1 has its equation here")
            d, g, s, bulk = (x.lower() for x in w[1:5])
            if bulk != s and m.get("gamma"):
                raise NotBaked(w[0], "a MOSFET with body effect")
            pol = 1.0 if m["kind"] == "nmos" else -1.0
            add(Element(name, "g", end(d), end(s), ("mos", across(g, s), across(d, s), (pol * m.get("vto", 0.0), m.get("kp", 2e-5), pol))))
            for x in {d, s} - {bulk}:                   # the junctions to its bulk, as level 1 has them
                p, n = (bulk, x) if pol > 0 else (x, bulk)
                add(Element(f"{name}.b{'d' if x == d else 's'}", "g", end(p), end(n), ("diode", across(p, n), (m.get("is", 1e-14), VT, 0.0, 1e-3))))
        elif k == "s":
            m = model(w, 5, ("sw",))
            ctrl = source.get(w[3].lower())
            if w[4] != "0" or not ctrl or ctrl[0] != "u":
                raise NotBaked(w[0], "a switch worked by the circuit, not by an input")
            ck.switches[ctrl[1]] = (m.get("vt", 0.0) + m.get("vh", 0.0), m.get("vt", 0.0) - m.get("vh", 0.0))
            on, off = 1 / m.get("ron", 1.0), 1 / m.get("roff", 1e12)
            add(Element(name, "g", end(a), end(b), op("mul", across(a, b), op("add", const(off), op("mul", ctrl, const(on - off))))))
        else:
            raise NotBaked(w[0], f"no equation for a {w[0][0]} line")
    if any(e.name.endswith(".cj") for e in ck.elements):
        ck.notes.append("a diode's junction capacitance is taken as constant, at its value for 0 V")
    return ck


# ----------------------------------------------------------------------------- a block
def _slopes(f: tuple, at: dict, rng: random.Random) -> tuple[float, dict]:
    """(value, {name: slope}) of a formula; the devices' slopes are drawn, over all they can be."""
    k = f[0]
    if k == "const":
        return f[1], {}
    if k in ("v", "i", "u"):
        return at[f], {f: 1.0}
    if k in ("diode", "mos"):
        parts = [_slopes(a, at, rng)[1] for a in f[1:-1]]
        out: dict = {}
        for d, g in zip(parts, [10 ** rng.uniform(-12, 1.5) for _ in parts]):
            for n, s in d.items():
                out[n] = out.get(n, 0.0) + s * g
        return 1e-3, out
    got = [_slopes(a, at, rng) for a in f[1:]]
    a, da = got[0]
    b, db = got[1] if len(got) > 1 else (0.0, {})
    if k == "add":
        v, ca, cb = a + b, 1.0, 1.0
    elif k == "sub":
        v, ca, cb = a - b, 1.0, -1.0
    elif k == "mul":
        v, ca, cb = a * b, b, a
    elif k == "div":
        b = b or 1e-12
        v, ca, cb = a / b, 1 / b, -a / b / b
    elif k == "sqrt":
        v = math.sqrt(max(a, 0.0))
        ca, cb = (0.5 / v if v else 0.0), 0.0
    elif k == "exp":
        v = math.exp(min(a, 80.0))
        ca, cb = v, 0.0
    elif k == "log":
        v, ca, cb = math.log(max(a, 1e-300)), 1 / max(a, 1e-300), 0.0
    elif k == "abs":
        v, ca, cb = abs(a), (1.0 if a >= 0 else -1.0), 0.0
    else:
        first = (a <= b) == (k == "min")
        v, ca, cb = (a if first else b), float(first), float(not first)
    out = {n: s * ca for n, s in da.items()}
    for n, s in db.items():
        out[n] = out.get(n, 0.0) + s * cb
    return v, out


class Block:
    """The sorted equations of some elements. ports: nodes another block holds at a voltage; this one answers with the current it
    takes from there, an unknown of its own ("i@node"). feeds: nodes of this block that others take current from: a port each
    too, whose value is that current."""

    def __init__(self, elements: list, ports: list, feeds: list, tol: float = 1e-3, floor: float = 1e-7, seed: int = 0):
        self.elements, self.ports, self.feeds, self.tol, self.floor = elements, list(ports), list(feeds), tol, floor
        held = set(ports)
        nodes, branches, inputs = [], [], []
        for e in elements:
            for n in (e.a, e.b, *(n for k, n in sorted(names_in(e.f)) if k == "v")):
                if n != "0" and n not in held and n not in nodes:
                    nodes.append(n)
            if e.kind in "vl":
                branches.append(e.name)
            for k, n in sorted(names_in(e.f)):
                if k == "u" and n not in inputs:
                    inputs.append(n)
        self.unknowns = [("v", n) for n in nodes] + [("i", b) for b in branches] + [("i", f"@{p}") for p in ports]
        self.at = {u: i for i, u in enumerate(self.unknowns)}
        self.inputs = inputs
        n = self.n = len(self.unknowns)
        self.var = {**self.at, **{("v", p): n + i for i, p in enumerate(ports)},
                    **{("feed", p): n + len(ports) + i for i, p in enumerate(feeds)}}
        self.np = len(ports) + len(feeds)
        self.var.update({("u", k): n + self.np + i for i, k in enumerate(inputs)})
        for e in elements:
            for x in names_in(e.f):
                if x not in self.var:
                    raise ValueError(f"{e.name} needs {x}, which is in another block")
        row = {**{x[1]: i for i, x in enumerate(self.unknowns) if x[0] == "v"}, **{p: self.at["i", f"@{p}"] for p in ports}, "0": -1}
        # linear: (row, variable, value); store: the same for C; const: per row; tapes: (row+, row-, formula)
        self.linear, self.store, self.k0, self.tapes = [], [], [0.0] * n, []
        for node, r in row.items():
            if r >= 0 and node not in held:
                self.linear.append((r, r, SHUNT))
        for p in ports:
            self.linear.append((row[p], row[p], -1.0))
        for p in feeds:
            self.linear.append((row[p], self.var["feed", p], 1.0))
        for e in elements:
            ra, rb = row[e.a], row[e.b]
            if e.kind == "c":
                for r, s in ((ra, 1.0), (rb, -1.0)):
                    for m, z in ((e.a, 1.0), (e.b, -1.0)):
                        if r >= 0 and m != "0":
                            self.store.append((r, self.var["v", m], s * z * e.value))
                continue
            if e.kind in "vl":
                i = self.at["i", e.name]
                self._put(i, -1, e.f)
                if e.kind == "l":
                    self.store.append((i, i, -e.value))
                self._put(ra, rb, ("i", e.name))
                continue
            self._put(ra, rb, e.f)
        self._order(seed)

    def _put(self, r1: int, r2: int, f: tuple):
        """Add a formula to row r1 and take it from r2: as numbers where it is linear with fixed factors, else as a tape."""
        if r1 < 0 and r2 < 0:
            return
        flat = self._flat(f)
        if flat is None:
            self.tapes.append((r1, r2, f))
            return
        for x, c in flat.items():
            for r, s in ((r1, 1.0), (r2, -1.0)):
                if r >= 0:
                    if x is None:
                        self.k0[r] += s * c
                    else:
                        self.linear.append((r, self.var[x], s * c))

    def _flat(self, f: tuple) -> dict | None:
        """{name: factor, None: constant}, if the factors are fixed numbers."""
        k = f[0]
        if k == "const":
            return {None: f[1]}
        if k in ("v", "i", "u"):
            return {f: 1.0}
        if k in ("add", "sub"):
            a, b = self._flat(f[1]), self._flat(f[2])
            if a is None or b is None:
                return None
            return {x: a.get(x, 0.0) + (b.get(x, 0.0) if k == "add" else -b.get(x, 0.0)) for x in {*a, *b}}
        if k in ("mul", "div"):
            a, b = self._flat(f[1]), self._flat(f[2])
            if a is not None and b is not None and set(b) == {None}:
                return {x: c * b[None] if k == "mul" else c / b[None] for x, c in a.items()}
            if k == "mul" and a is not None and b is not None and set(a) == {None}:
                return {x: c * a[None] for x, c in b.items()}
        return None

    # -- the order of elimination
    def _samples(self, seed: int, count: int = 24) -> list:
        """Matrices as they can come up: any step length, any state of the devices, any input."""
        rng, out = random.Random(seed), []
        for k in range(count):
            at = {x: (rng.choice((0.0, 1.0)) if x[0] == "u" else rng.uniform(0, 5) if x[0] == "v" else rng.uniform(-0.1, 0.1))
                  for x in self.var}
            m: dict = {}
            for r, c, v in self.linear:
                if c < self.n:
                    m[r, c] = m.get((r, c), 0.0) + v
            g = 10 ** rng.uniform(1, 13)
            for r, c, v in self.store:
                if c < self.n:
                    m[r, c] = m.get((r, c), 0.0) + g * v
            for r1, r2, f in self.tapes:
                for x, s in _slopes(f, at, rng)[1].items():
                    if self.var[x] < self.n:
                        for r, z in ((r1, 1.0), (r2, -1.0)):
                            if r >= 0:
                                m[r, self.var[x]] = m.get((r, self.var[x]), 0.0) + z * s
            out.append(m)
        return out

    def probe(self, col: int, step: float, count: int = 12) -> list:
        """[(matrix, column)] over the states of the parts: dF/dx and dF/d(variable `col`), with what is stored seen over `step`."""
        rng, out = random.Random(1), []
        for _ in range(count):
            at = {x: (rng.choice((0.0, 1.0)) if x[0] == "u" else rng.uniform(0, 5) if x[0] == "v" else rng.uniform(-0.1, 0.1))
                  for x in self.var}
            m: dict = {}
            for r, c, v in [*self.linear, *((r, c, v / step) for r, c, v in self.store)]:
                m[r, c] = m.get((r, c), 0.0) + v
            for r1, r2, f in self.tapes:
                for x, s in _slopes(f, at, rng)[1].items():
                    for r, z in ((r1, 1.0), (r2, -1.0)):
                        if r >= 0:
                            m[r, self.var[x]] = m.get((r, self.var[x]), 0.0) + z * s
            out.append(({k: v for k, v in m.items() if k[1] < self.n}, {r: v for (r, c), v in m.items() if c == col}))
        return out

    def stores(self) -> int:
        """How many numbers it remembers: capacitors and inductors that aren't tied to each other."""
        a = np.zeros((self.n, self.n))
        for r, c, v in self.store:
            if c < self.n:
                a[r, c] += v
        big = np.sqrt(np.abs(np.diag(a)))
        big[big == 0] = 1
        return int(np.linalg.matrix_rank(a / big / big[:, None], tol=1e-9)) if self.n else 0

    def memory(self) -> tuple:
        """How long each unknown remembers: the time after which half of a push on it alone is gone, the longest over the states of
        the parts. Seconds; 0 for one that stores nothing. And the block's longest time constant, of all it stores together."""
        n, out, slowest = self.n, np.zeros(self.n), 0.0
        own = sorted({r for r, c, _ in self.store if r == c})
        if not own:
            return out.tolist(), slowest
        store = np.zeros((n, n))
        for r, c, v in self.store:
            if c < n:
                store[r, c] += v
        for m, _ in self.probe(-1, math.inf):
            a = np.zeros((n, n))
            for (r, c), v in m.items():
                a[r, c] = v
            with contextlib.suppress(np.linalg.LinAlgError):
                slowest = max(slowest, float(np.abs(np.linalg.eigvals(np.linalg.solve(a, store))).max()))
            for h in 10.0 ** np.arange(-8, 3.1, 0.25):           # what is left after a backward Euler step of h
                try:
                    left = np.linalg.solve(a + store / h, store / h)
                except np.linalg.LinAlgError:
                    continue
                for i in own:
                    if abs(left[i, i]) > 0.5:
                        out[i] = max(out[i], h * 10 ** 0.25)        # the next one tried: rather too long than too short
        return out.tolist(), slowest

    def _order(self, seed: int):
        """Pivots that are large enough in every sample and fill in least (Markowitz), then the elimination as lists."""
        mats = self._samples(seed)
        places = {k for m in mats for k in m}
        rows: dict = {}
        cols: dict = {}
        for r, c in places:
            rows.setdefault(r, set()).add(c)
            cols.setdefault(c, set()).add(r)
        for i in range(self.n):
            if not rows.get(i) or not cols.get(i):
                raise NotBaked(self.unknowns[i][1], "nothing in the circuit sets it")
        place = {k: i for i, k in enumerate(sorted(places))}
        lu, forward, backward, order = [], [], [], []
        for _ in range(self.n):
            best = None
            for limit in (1e-2, 1e-5, 1e-9):
                for r, cs in rows.items():
                    top = [max((abs(m.get((r, c), 0.0)) for c in cs), default=0.0) for m in mats]
                    for c in cs:
                        share = min((abs(m.get((r, c), 0.0)) / t if t else 0.0) for m, t in zip(mats, top))
                        if share < limit:
                            continue
                        cost = ((len(cs) - 1) * (len(cols[c]) - 1), -share, r, c)
                        if best is None or cost < best:
                            best = cost
                if best:
                    break
            if best is None:
                left = ", ".join(sorted(self.unknowns[c][1] for c in cols)[:6])
                raise NotBaked(left, "no order of elimination works for every state of the parts")
            r, c = best[2:]
            order.append((r, c))
            below = sorted(cols[c] - {r})
            right = sorted(rows[r] - {c})
            lu += [place[r, c], len(below)]
            forward += [len(below)]
            for i in below:
                lu += [place[i, c], len(right)]
                forward += [i, place[i, c]]
                for j in right:
                    if (i, j) not in place:
                        place[i, j] = len(place)
                        rows[i].add(j)
                        cols[j].add(i)
                    lu += [place[i, j], place[r, j]]
                for m in mats:
                    q = m.get((i, c), 0.0) / m[r, c]
                    if q:
                        for j in right:
                            m[i, j] = m.get((i, j), 0.0) - q * m.get((r, j), 0.0)
                rows[i].discard(c)
            backward.append([place[r, c], len(right), *(x for j in right for x in (place[r, j], j))])
            for j in right:
                cols[j].discard(r)
            del rows[r], cols[c]
        self.place, self.lu, self.order = place, lu, order
        self.solve = forward + [x for b in reversed(backward) for x in b]

    # -- as arrays
    def arrays(self, model_inputs: dict) -> dict:
        n, place = self.n, self.place
        ops, oa, ob, ok, pos1, pos2, first, last, lin, row1, row2 = ([] for _ in range(11))

        def emit(o: str, a=0, b=0, k=0.0, p1=-1, p2=-1) -> int:
            for q, x in zip((ops, oa, ob, ok, pos1, pos2), (OPS[o], a, b, float(k), p1, p2)):
                q.append(x)
            return len(ops) - 1

        def tape(f: tuple, r1: int, r2: int, seen: dict) -> int:
            if f in seen:
                return seen[f]
            k = f[0]
            if k == "const":
                i = emit("const", k=f[1])
            elif k in ("v", "i", "u"):
                x = self.var[f]
                i = emit("var", x, p1=place[r1, x] if r1 >= 0 and x < n else -1, p2=place[r2, x] if r2 >= 0 and x < n else -1)
            elif k == "diode":
                i = emit("diode", tape(f[1], r1, r2, seen), k=f[2][0])
                for x in f[2][1:]:
                    emit("room", k=x)
            elif k == "mos":
                a, b = tape(f[1], r1, r2, seen), tape(f[2], r1, r2, seen)
                i = emit("mos", a, b, f[3][0])
                for x in f[3][1:]:
                    emit("room", k=x)
            else:
                i = emit(k, *(tape(a, r1, r2, seen) for a in f[1:]))
            seen[f] = i
            return i
        for r1, r2, f in self.tapes:
            first.append(len(ops))
            tape(f, r1, r2, {})
            last.append(len(ops))
            lin.append(1 if degree(f) <= 1 else 0)
            row1.append(r1)
            row2.append(r2)
        mat: dict = {}
        for r, c, _ in self.linear:
            if c < n:
                mat.setdefault(r, set()).add(c)
        for (r1, r2, f), one in zip(self.tapes, lin):
            for x in names_in(f) if one else ():
                if self.var[x] < n:
                    for r in (r1, r2):
                        if r >= 0:
                            mat.setdefault(r, set()).add(self.var[x])
        m_from, m_pos, m_col = [0], [], []
        for r, _ in self.order:
            for c in sorted(mat.get(r, ())):
                m_pos.append(place[r, c])
                m_col.append(c)
            m_from.append(len(m_pos))
        lin_sum: dict = {}
        for r, c, v in self.linear:
            lin_sum[r, c] = lin_sum.get((r, c), 0.0) + v
        store: dict = {}
        for r, c, v in self.store:
            store[r, c] = store.get((r, c), 0.0) + v
        own = {k: v for k, v in store.items() if k[1] < n}
        far = {k: v for k, v in store.items() if k[1] >= n}
        mem, slowest = self.memory()
        return {"mem": mem, "slowest": slowest, "n": n, "np": self.np, "nu": len(self.inputs), "nz": len(place), "inputs": [model_inputs[i] for i in self.inputs],
                "cPos": [place[k] for k in own], "cRow": [k[0] for k in own], "cCol": [k[1] for k in own], "cVal": list(own.values()),
                "cpRow": [k[0] for k in far], "cpCol": [k[1] - n for k in far], "cpVal": list(far.values()),
                "gRow": [k[0] for k in lin_sum], "gVar": [k[1] for k in lin_sum],
                "gPos": [place[k] if k[1] < n else -1 for k in lin_sum], "gVal": list(lin_sum.values()), "k0": self.k0,
                "eFrom": first, "eTo": last, "eLinear": lin, "eRow1": row1, "eRow2": row2, "op": ops, "oa": oa, "ob": ob, "ok": ok,
                "pos1": pos1, "pos2": pos2, "lu": self.lu, "solve": self.solve, "rowAt": [r for r, _ in self.order],
                "colAt": [c for _, c in self.order], "matFrom": m_from, "matPos": m_pos, "matCol": m_col,
                "atol": [self.tol if u[0] == "v" else self.tol / 10 for u in self.unknowns], "rtol": self.tol, "floor": self.floor}
