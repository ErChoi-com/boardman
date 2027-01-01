"""kicad_mcp/bake on circuits it was never told about: their lines or gates in, a small model out, held against ngspice, a formula
or the gates themselves. No shortcuts: known.py isn't imported here, and the last test checks that nothing in the core does."""
from __future__ import annotations

import ast
import itertools
import json
import math
import random
import shutil
import subprocess
import time
from pathlib import Path

import pytest

import kicad_mcp
from kicad_mcp.bake import bake as K
from kicad_mcp.bake import logic as G
from kicad_mcp.bake.to_js import SOURCE, TARGET, to_js

DATA = Path(kicad_mcp.__file__).parent / "data" / "bake"


# ----------------------------------------------------------------------------- logic
def _jk(p, j, k, clk, q, nq, reset=None):
    """An edge-triggered JK flip-flop from NAND and NOT gates only."""
    r = [reset] if reset else []

    def g(n, kind, ins, out=None):
        return G.gate(p + n, kind, ins, out or p + n)
    return [g("a", "nand", [j, nq]), g("b", "not", [k]), g("c", "nand", [p + "b", q]), g("d", "nand", [p + "a", p + "c"]),
            g("1", "nand", [p + "4", p + "2"]), g("2", "nand", [p + "1", clk, *r]), g("3", "nand", [p + "2", clk, p + "4"]),
            g("4", "nand", [p + "3", p + "d", *r]), g("5", "nand", [p + "2", nq], q), g("6", "nand", [q, p + "3", *r], nq)]


def _counter(n):
    cells, t = [], "T"
    for i in range(n):
        if i:
            cells.append(G.gate(f"t{i}", "and", [t, f"q{i - 1}"], f"t{i}"))
            t = f"t{i}"
        cells += _jk(f"f{i}", t, t, "C", f"q{i}", f"n{i}", "R")
    return cells, ["T", "C", "R"], [f"q{i}" for i in range(n)]


def _pulse(net, v, s, name, turns=1):
    for _ in range(turns):
        for y in (1, 0):
            v, s, _ = net.run(v, s, {name: y})
    return v, s


def test_a_jk_flip_flop_given_as_gates_keeps_one_bit():
    """Ten gates, of which 1 bit is left; the machine does J, K, both and neither at a rising clock.
    Catches: states that nobody can tell apart kept, a state lost, the bit not found."""
    b = G.bake_logic(_jk("", "J", "K", "C", "Q", "nQ"), ["J", "K", "C"], ["Q"])
    m, = b.machines
    assert m.bits == 1 and len(m.shows) == 4 and not b.checked["wrong"] and b.checked["moves"] > 1000, (m.bits, b.checked)
    at = next(k for k in range(4) if m.shows[k] == (0,) and m.next[k][0] == k)
    said = []
    for j, k in ((1, 0), (0, 0), (0, 1), (1, 1), (1, 1), (1, 0)):
        for c in (0, 1, 0):
            at = m.next[at][j | k << 1 | c << 2]
        said.append(m.shows[at][0])
    assert said == [1, 1, 0, 1, 0, 1], said


@pytest.mark.parametrize("bits", [2, 4])
def test_a_counter_of_such_flip_flops_is_its_count(bits):
    """Catches: the whole split where it needn't be, gates of the inside left, a count that skips or doesn't wrap."""
    b = G.bake_logic(*_counter(bits))
    m, = b.machines
    assert m.bits == bits and len(m.shows) == 2 * 2 ** bits and not b.checked["wrong"], (m.bits, len(m.shows), b.checked)
    assert b.checked["work_baked"] == 1 and b.checked["work_gates"] > 20, b.checked
    x = {"T": 1, "C": 0, "R": 0}
    at = m.next[0][sum(x[n] << i for i, n in enumerate(m.ins))]
    got = []
    for c in range(2 ** bits + 2):
        for y in (0, 1):
            at = m.next[at][sum({**x, "R": 1, "C": y}[n] << i for i, n in enumerate(m.ins))]
        got.append(sum(v << i for i, v in enumerate(m.shows[at])))
    assert got == [(c + 1) % 2 ** bits for c in range(2 ** bits + 2)], got


def test_something_odd_keeps_its_hidden_memory_and_its_glitch():
    """A pulse maker sets a latch that shows only while K is high, beside a C-element: two bits, one of them hidden, and a pulse on
    the way that the next block may notice. Catches: memory dropped because nothing shows it now, glitches dropped."""
    g = G.gate
    cells = [g("i1", "not", ["A"], "a1"), g("i2", "not", ["a1"], "a2"), g("i3", "not", ["a2"], "a3"), g("p", "and", ["A", "a3"], "pulse"),
             g("m1", "and", ["A", "B"], "m1"), g("m2", "and", ["A", "c"], "m2"), g("m3", "and", ["B", "c"], "m3"),
             g("m4", "or", ["m1", "m2", "m3"], "c"), g("s1", "nand", ["pulse", "B"], "s_"), g("s2", "nand", ["s_", "hn"], "h"),
             g("r1", "not", ["Z"], "z_"), g("s3", "nand", ["z_", "h"], "hn"), g("k", "and", ["h", "K"], "o1"), g("x", "xor", ["pulse", "c"], "o2")]
    b = G.bake_logic(cells, ["A", "B", "Z", "K"], ["o1", "o2"])
    m, = b.machines
    assert m.bits == 2 and m.waves and not b.checked["wrong"], (m.bits, len(m.waves), b.checked)


def test_too_many_states_are_split_and_what_swings_for_ever_stays_gates():
    """A 13-bit counter goes past the limit and comes out in two machines that count together; a ring of three inverters has no rest
    to be found. Catches: no end, a limit passed over in silence, a machine for something that never settles."""
    b = G.bake_logic(*_counter(13))
    assert [p["did"] for p in b.path] == ["split", "kept", "kept", "apart"] and "reactions" in b.path[0]["why"], b.path
    assert len(b.machines) == 2 and sum(len(m.made_of) for m in b.machines) == 142 and not b.checked["wrong"], b.checked
    ring = [G.gate("a", "nand", ["E", "c"], "a"), G.gate("b", "not", ["a"], "b"), G.gate("c", "not", ["b"], "c")]
    b = G.bake_logic(ring, ["E"], ["c"])
    assert "swings for ever" in b.path[0]["why"] and len(b.machines) == 2, b.path


def test_every_state_random_gates_can_rest_in_is_one_they_wake_up_in():
    """Random gates with feedback: each resting state, found by trying every value of every net, is among the machine's power-up
    states with the same outputs. Catches: a state only reached at power-up left out, a gate that feeds itself ending in an error."""
    checked = 0
    for seed in range(14):
        r = random.Random(seed)
        ins, outs, cells = ["i0", "i1", "i2"], [f"n{k}" for k in range(7)], []
        for k in range(7):
            kind = r.choice(["not", "nand", "nand", "nor", "and", "or", "xor"])
            pool = ins + (outs if r.random() < 0.5 else outs[:k])
            cells.append(G.gate(f"g{k}", kind, r.sample(pool, 1 if kind == "not" else r.choice([2, 2, 3])), outs[k], r.choice([7, 10, 13, 20])))
        b = G.bake_logic(cells, ins, r.sample(outs, 3))
        assert not b.checked["wrong"], (seed, b.checked)
        m = b.machines[0]
        if len(b.machines) != 1 or isinstance(m, G.Gate):
            continue
        for v in itertools.product((0, 1), repeat=10):
            w = dict(zip(ins + outs, v))
            if all(w[c.out] == c.table[sum(w[i] << j for j, i in enumerate(c.ins))] for c in cells):
                x, shown = sum(w[i] << j for j, i in enumerate(m.ins)), tuple(w[o] for o in m.outs)
                assert any(y == x and m.shows[a] == shown for a, y in m.wakes), (seed, w)
                checked += 1
    assert checked > 30, checked


def test_ten_inputs_are_explored_one_at_a_time_and_say_so():
    """Catches: an error when two of them change at once, a limit nobody is told of."""
    cells = [G.gate("a", "and", [f"i{k}" for k in range(5)], "a"), G.gate("o", "or", [f"i{k}" for k in range(5, 10)], "o"),
             G.gate("s", "nand", ["a", "r"], "q"), G.gate("t", "nand", ["o", "q"], "r")]
    b = G.bake_logic(cells, [f"i{k}" for k in range(10)], ["q"])
    assert "one at a time" in b.path[0]["why"] and not b.checked["wrong"], b.path
    m, = b.machines
    net = G.Net([m], m.ins, m.outs)
    for a, x in m.wakes[:8]:
        start = [x >> k & 1 for k in range(10)]
        _, (s,), _ = net.run([*start, m.shows[a][0]], [a], {f"i{k}": 1 for k in range(5)} | {f"i{k}": 0 for k in range(5, 10)})
        assert m.shows[s] == (0,), (a, x)           # `a` high and `o` low: r is high, so q is low


# ----------------------------------------------------------------------------- circuits
@pytest.fixture(scope="module")
def node():
    exe = shutil.which("node")
    if not exe:
        pytest.skip("no node")
    p = subprocess.Popen([exe, str(DATA / "runner.mjs")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")

    def run(q):
        p.stdin.write(json.dumps(q) + "\n")
        p.stdin.flush()
        return json.loads(p.stdout.readline())
    yield run
    p.stdin.close()
    p.wait(20)
    p.stdout.close()


def _line(name, node, level=0.0):
    return f"V{name} {node} 0 PULSE({level} {level} 0 1n 1n 1 1000)"


def _against_ngspice(lines, watch, can, run, slice_s=1e-4, rows=None, **k):
    from kicad_mcp.sim.cosim_live import spice_rows
    from kicad_mcp.sim.cosim_spice import ngspice_lib
    try:
        ngspice_lib()
    except (FileNotFoundError, OSError) as e:
        pytest.skip(f"ngspice: {e}")
    b = K.bake(lines, watch, K.random_probe(can, slice_s, 60, 1), run, **k)
    p = K.random_probe(can, slice_s, 40, 2)
    r = K.tried(b.model, b.save, K.read(lines), p, run)
    exact, _ = spice_rows(lines, watch, set(), p)
    if rows is not None:
        rows += [r["rows"], exact]
    return b, K.distance(r["rows"], exact, watch)


FILTER = [".options method=gear rshunt=1e9 reltol=1e-3", _line("in", "in", 0), "R1 in a 1k", "C1 a 0 100n", "R2 a b 4.7k", "C2 b 0 47n",
          "R3 b c 10k", "C3 c 0 10n"]


def test_a_chain_of_filters_matches_ngspice_and_its_formula(node):
    """Three RC stages with levels and a PWM: within 5 mV of ngspice at every slice's end, three things stored; a step ends at its level.
    Catches: a stage that doesn't load the one before, a wrong time constant, a PWM averaged where it shows."""
    rows = []
    b, off = _against_ngspice(FILTER, ["v(a)", "v(b)", "v(c)"], {"vin": {"levels": (0, 3.3), "pwm": [2e4]}}, node, 5e-4, rows)
    ends = max(abs(x[0] - y[0]) for r, e in zip(*rows) for x, y in zip(r, e))
    assert off["v"][0] < 1e-2 and ends < 5e-3 and sum(x["stores"] for x in b.blocks) == 3, (off, ends, b.blocks)
    ck = K.read(FILTER[:4])                       # one stage: 3 V x (1 - exp(-t / RC))
    p = K.Probe({"vin": 0.0}, [[1, "vin", 3.0]], 5e-5, 9)
    one = K.bake(FILTER[:4], ["v(a)"], p, node)
    got = [r[0][0] for r in K.tried(one.model, one.save, ck, p, node)["rows"]]
    want = [3 * (1 - math.exp(-max(s, 0) * 5e-5 / 1e-4)) for s in range(9)]
    assert max(abs(x - y) for x, y in zip(got, want)) < 2e-3, list(zip(got, want))


def test_a_mosfet_amplifier_matches_ngspice(node):
    """A common-source stage with its bias divider and coupling capacitors, driven over all of its range, into its limits.
    Catches: a wrong slope of the transistor, its two regions mixed up, an operating point that isn't found."""
    lines = [".options method=gear rshunt=1e9 reltol=1e-3", ".model nfet nmos (level=1 vto=1.2 kp=20m)", "Vdd vdd 0 dc 5", _line("in", "in", 0),
             "R0 in s 1k", "C1 s g 1u", "R1 vdd g 300k", "R2 g 0 150k", "M1 d g e e nfet", "R3 e 0 100", "R4 vdd d 1k", "C2 d o 1u", "R5 o 0 10k", "C3 d 0 1n"]
    rows = []
    b, _ = _against_ngspice(lines, ["v(d)", "v(e)", "v(o)", "v(g)"], {"vin": {"levels": (-1.5, 1.5)}}, node, 5e-4, rows)
    worst = max(abs(x[0] - y[0]) for r, e in zip(*rows) for x, y in zip(r, e))      # at the slices' ends: ngspice's means are coarse after a step
    assert worst < 2e-3 and b.blocks[0]["stores"] == 3, (worst, b.blocks)


def test_every_slice_ends_where_a_pwm_has_left_the_filter(node):
    """35 % of 1 kHz into 10k / 100n in 0.1 ms slices, 2 s of it: each slice's last value is the exact one at its phase.
    Catches: the value at the start of a leap over periods taken from an older one, a leap that drifts."""
    lines = [FILTER[0], _line("in", "in", 0), "R1 in a 10k", "C1 a 0 100n"]
    p = K.Probe({"vin": 0.0}, [[0, "vin", 1e3, 0.35]], 1e-4, 20000)
    b = K.bake(lines, ["v(a)"], K.Probe({"vin": 0.0}, [[0, "vin", 1e3, 0.35]], 1e-4, 60), node, steady=[p])
    rows = K.tried(b.model, b.save, K.read(lines), p, node)["rows"]
    on, off = math.exp(-0.35), math.exp(-0.65)
    top = (1 - on) / (1 - on * off)
    want = [(1 - (1 - top * off) * math.exp(-t)) if t <= 0.35 else top * math.exp(0.35 - t) for t in [x / 10 for x in range(1, 11)]]
    wrong = max(abs(r[0][0] - want[s % 10]) for s, r in enumerate(rows) if s >= 200)
    assert b.model["noLeaps"] == 0 and wrong < 3e-3, wrong


def test_slow_nodes_and_zeners_follow_their_equations(node):
    """A 100 s RC given 9 mV gets 1 - exp(-2) of it in 200 s; a Zener with N = 2 breaks down along N Vt, as in ngspice.
    Catches: a slow node put to sleep before it has got there, the breakdown's slope taken without N."""
    for store in (["C1 a 0 1m"], ["C1 a 0 500u", "R2 a b 1", "C2 b 0 500u"]):
        slow = [FILTER[0], _line("in", "in", 0), "R1 in a 100k", *store]
        p = K.Probe({"vin": 0.0}, [[1, "vin", 0.009]], 10.0, 21)
        b = K.bake(slow, ["v(a)"], p, node)
        got = K.tried(b.model, b.save, K.read(slow), p, node)["rows"][-1][0][0]
        assert abs(got - 0.009 * (1 - math.exp(-2))) < 3e-4, (store, got)
    rows = []
    _against_ngspice([FILTER[0], ".model z d (is=1e-14 n=2 rs=1 bv=5.1 ibv=1m cjo=1p)", _line("in", "in", 0), "R1 in a 100", "D1 0 a z"], ["v(a)"],
                     {"vin": {"levels": (0, 12)}}, node, 5e-4, rows)
    assert max(abs(x[0][0] - y[0][0]) for x, y in zip(*rows)) < 5e-3


def test_a_model_that_never_settles_is_given_up(node):
    """Two blocks that drive each other the wrong way: the cut between them is refused after a set amount of work, and a circuit
    that has no operating point is refused with a reason. Catches: a bake that hangs its simulator, which has no other way out."""
    lines = [FILTER[0], "V1 s 0 dc 1", "R0 s a 1k", "C1 a 0 1n", "R2 a d 1", "R3 d 0 1"]
    ck = K.read(lines)
    p = K.Probe({}, [], 5e-4, 20)
    groups = K.pieces(ck.elements, frozenset({"a"}))
    far = K.Plan(frozenset({"a"}), groups, {"a": next(i for i, g in enumerate(groups) if any(e.name == "r0" for e in g))}, {"a": 100.0})
    _, model, save = K.build(ck, far, 1e-3, [1e-7] * len(groups), ["v(a)"])
    t0 = time.monotonic()
    r = K.tried(model, save, ck, p, node, most=2e7)
    assert not r["good"] and time.monotonic() - t0 < 5, r
    b = K.bake(lines, ["v(a)"], p, node)
    assert K.tried(b.model, b.save, ck, p, node)["rows"][-1][0][0] == pytest.approx(2 / 1002, rel=1e-2), b.path
    few = K.tried(b.model, b.save, ck, p, node, most=1.0)
    assert not few["good"] and not few["rows"], few         # out of work already at the start


def _random_circuit(seed):
    """Resistors reach every net from two inputs and a supply; capacitors, coils, diodes and MOSFETs lie anywhere, either way round."""
    r = random.Random(seed)
    n = r.randint(3, 14)
    nets, have = [f"n{i}" for i in range(n)], ["ina", "inb", "vcc"]
    lines = [FILTER[0], ".model nf nmos (level=1 vto=1.5 kp=0.5)", ".model pf pmos (level=1 vto=-1.5 kp=0.3)", ".model dd d (is=1e-12 n=1.5 rs=0.5 cjo=5p)",
             ".model sch d (is=1e-7 n=1.05 rs=0.1 cjo=50p)", "Vs vs 0 dc 5", "Rs vs vcc 0.2", "Cs vcc 0 10u", _line("a", "ina"), _line("b", "inb")]

    def some(a, b):
        return f"{10 ** r.uniform(a, b):.4g}"
    for i, x in enumerate(nets):
        lines += [f"R{i} {r.choice(have if i > 2 else [have[i]])} {x} {some(1.5, 5)}"]
        have.append(x)
        lines += [f"C{i} {x} 0 {some(-10, -5.3)}"]
    for j in range(r.randint(2, n + 3)):
        kind = r.choice("RRCCDDZMMPL")
        a, b = r.sample([*nets, "vcc", "0"], 2)
        g = r.choice(nets)
        if kind in "RC":
            lines.append(f"{kind}x{j} {a} {b} {some(1.5, 5) if kind == 'R' else some(-10, -6)}")
        elif kind in "DZ":
            lines.append(f"D{j} {a} {b} {'dd' if kind == 'D' else 'sch'}")
        elif kind in "MP" and a != "0":
            lines.append(f"M{j} {a} {g} {b} {b} nf" if kind == "M" else f"M{j} {a} {g} vcc vcc pf")
        elif kind == "L":
            lines += [f"L{j} {a} l{j} {some(-5, -2)}", f"Rl{j} l{j} {b} {some(0, 2)}"]
    return lines, [f"v({x})" for x in [*nets, "vcc"]], {"va": {"levels": (0, 3.3)}, "vb": {"states": [0.0, 3.3], "pwm": [r.choice([500.0, 2e3, 2e4])]}}


@pytest.mark.parametrize("seed,why", [(13, "a MOSFET conducts backwards"), (1257, "a cut that settles only while a diode is off"), (2216, "long steps are too coarse")])
def test_random_circuits_match_ngspice(node, seed, why, monkeypatch):
    """Three of the random circuits that an earlier bake got wrong by 0.1 to 22 V, on inputs that nothing was chosen by, against ngspice with fine steps.
    Every change that seems close enough is kept here, faster or not: which ones are must not depend on this machine's speed."""
    monkeypatch.setattr(K, "WORTH", 1e9)
    lines, watch, can = _random_circuit(seed)
    lines[0] = lines[0].replace("reltol=1e-3", "reltol=1e-5 abstol=1e-14 vntol=1e-9 chgtol=1e-17")
    b, off = _against_ngspice(lines, watch, can, node, 5e-4, limits=K.Limits(fast=0.0), proof=[K.random_probe(can, 5e-4, 40, 100 + k) for k in range(6)])
    assert off["v"][0] < 0.02, (why, off, b.path)
    assert seed != 1257 or any("taken back" in x["why"] for x in b.path), b.path


def test_a_line_it_has_no_equation_for_is_named():
    """Catches: a part left out in silence."""
    for line, why in (("T1 a 0 b 0 z0=50 td=1n", "no equation for a T line"), ("Q1 a b 0 npn", "no equation for a Q line")):
        with pytest.raises(K.NotBaked) as e:
            K.read([*FILTER, line])
        assert why in str(e.value) and line.split()[0] in str(e.value), e.value


def test_one_solver_in_two_languages_and_no_shortcut_in_the_core():
    """Catches: BakedCircuit.mjs out of date (python -m kicad_mcp.bake.to_js), the general procedure leaning on known circuits."""
    assert TARGET.read_text(encoding="utf-8") == to_js(SOURCE.read_text(encoding="utf-8"))
    for f in ("bake", "equations", "logic"):
        tree = ast.parse((Path(K.__file__).parent / f"{f}.py").read_text(encoding="utf-8"))
        used = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert "known" not in used, f


def test_a_shortcut_finds_the_same_model_sooner(node):
    """Twelve filters on one supply: with the hint fewer cuts are tried, and what comes out is as close.
    Catches: a hint that changes what is kept, or that hides the circuit's other cuts when it knows none of its nets."""
    from kicad_mcp.bake.known import rails
    todo = [("cut", "a"), ("cut", "n__3v3_236b372e"), ("floor", 1e-6)]
    assert rails(None, todo) == todo[1:] and rails(None, todo[::2]) == todo[::2]
    lines = [FILTER[0], "V1 raw 0 dc 5", "B1 vr 0 V=min(3.3, v(raw))", "R0 vr n_3v3 0.1", "C0 n_3v3 0 1u"]
    for i in range(12):
        lines += [_line(f"i{i}", f"i{i}", 0), f"B{i}h n_3v3 a{i} I=(v(n_3v3)-v(a{i}))*v(i{i})/40", f"B{i}l a{i} 0 I=v(a{i})*(1-v(i{i}))/40",
                  f"R{i} a{i} b{i} 1k", f"C{i} b{i} 0 100n"]
    rng = random.Random(3)
    p = K.Probe({f"vi{i}": 0.0 for i in range(12)}, [[s, f"vi{rng.randrange(12)}", rng.choice([0.0, 1.0])] for s in range(1, 50, 2)], 5e-4, 50)
    watch = ["v(n_3v3)", *(f"v(b{i})" for i in range(12))]
    all_of_it = K.Limits(fast=0.0)          # where it stops as soon as it is fast enough, this computer's speed at that moment sets the number of tries
    slow, quick = K.bake(lines, watch, p, node, all_of_it), K.bake(lines, watch, p, node, all_of_it, hints=rails)
    a, b = (K.tried(x.model, x.save, K.read(lines), p, node)["rows"] for x in (slow, quick))
    assert K.distance(a, b, watch)["v"][0] < 5e-3 and len(quick.path) < len(slow.path), (len(quick.path), len(slow.path))


def test_a_zener_that_just_begins_to_conduct_has_a_state_to_rest_in(node):
    """A clamp whose working point lies between leakage and the rated breakdown current, with no series resistance to hide it. Catches: a step in the breakdown's curve
    (from 5 % of the rated current to none), where no voltage fits and the solver went round for ever."""
    lines = [FILTER[0], ".model dz d (is=1e-12 n=1.2 rs=5 bv=3.3 ibv=1m cjo=80p)", "Vs vcc 0 dc 5", _line("a", "ina"), "R1 vcc z 2937", "D1 0 z dz", "R2 ina z 118.5k",
             "C1 z 0 66n", "R3 z o 17k", "C2 o 0 77n"]
    b, off = _against_ngspice(lines, ["v(z)", "v(o)"], {"va": {"levels": (0, 3.3)}}, node, 5e-4)
    assert off["v"][0] < 0.01, (off, b.path)
    for rail in (3.2, 3.25, 3.3, 3.35, 3.4):
        lines[2] = f"Vs vcc 0 dc {rail + 0.05}"
        assert _against_ngspice(lines, ["v(z)", "v(o)"], {"va": {"levels": (0, 3.3)}}, node, 5e-4)[1]["v"][0] < 0.01, rail


def test_a_floating_net_goes_on_drooping_while_a_pwm_runs(node):
    """An H-bridge with its switches off: a PWM too low for the MOSFETs' gates, and the motor held by its diodes' capacitance alone. Catches: the leap over the PWM's periods
    letting a net that only drifts stand still, because how much its drift changed was next to nothing (0.37 V off after 4 ms)."""
    off = ["Ra ina ga 100", "Rb inb gb 100", "M1 x ga 0 0 nf", "M2 y gb 0 0 nf", "Rpa vcc pa 1k", "Rpb vcc pb 1k", "M3 pa gb 0 0 nf", "M4 pb ga 0 0 nf", "M5 x pa vcc vcc pf",
           "M6 y pb vcc vcc pf", "D1 0 x sch", "D2 0 y sch", "D3 x vcc sch", "D4 y vcc sch", "L1 x m 0.00026", "Rm m y 18.65"]
    lines = [FILTER[0], ".model nf nmos (level=1 vto=1.5 kp=0.5)", ".model pf pmos (level=1 vto=-1.5 kp=0.3)", ".model sch d (is=1e-7 n=1.05 rs=0.1 cjo=50p)",
             "Vs vs 0 dc 5", "Rs vs vcc 0.05", "Cs vcc 0 47u", _line("a", "ina"), _line("b", "inb"), *off]
    can = {"va": {"states": [0.0, 3.3]}, "vb": {"states": [0.0, 1.0], "pwm": [1e5]}}
    b = K.bake(lines, ["v(x)", "v(y)"], K.random_probe(can, 5e-4, 60, 1), node)
    p = K.Probe(start={"va": 3.3, "vb": 0.0}, changes=[[1, "vb", 1e5, 0.4], [4, "va", 0.0]], slice_s=5e-4, slices=14)
    x = [K.tried(b.model, b.save, K.read(lines), p, node)["rows"][-1][1][3],
         K.tried(b.model, b.save, K.read(lines), p, lambda q: node({**q, "leaps": False}))["rows"][-1][1][3]]
    assert x[1] < 2.4 and abs(x[0] - x[1]) < 0.01, x
