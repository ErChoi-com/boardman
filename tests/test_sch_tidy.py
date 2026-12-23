"""Re-laying out a schematic never changes what it connects: after tidy_schematic (and
arrange_symbols, untangle_labels) kicad-cli's netlist has the same nets with the same pins, ERC
has no new error types, lint_schematic no new errors, no two symbol bodies overlap, every symbol
and wire sits on the 1.27 mm grid inside the paper, and tidying a tidy sheet changes nothing.

Why: a re-layout is only useful if it is trusted blindly. KiCad connects pins and power pins only
at wire ends, labels anywhere along a wire, and a wire end touching the middle of another wire
only through a junction; one stub drawn a grid off, or a label landing on a passing wire, would
silently re-wire the board. The generated sheets lean on the hard cases: parts stacked so their
pins touch, a pin carrying two names (label + power symbol), PWR_FLAGs, no-connects, multi-unit
op-amps, rotated and mirrored parts, wires drawn straight through other parts.
"""
from __future__ import annotations

import itertools
import math
import re
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import sch_tidy
from kicad_mcp import schematic as SC
from kicad_mcp import sexpr as S
from kicad_mcp.batch import sch_apply
from kicad_mcp.cli_tools import run_erc
from kicad_mcp.project import create_project
from kicad_mcp.schematic_extra import lint_schematic
from kicad_mcp.sync import get_netlist

M = sch_tidy
ALLOWED = (ValueError, KeyError, FileNotFoundError, TypeError)
GRID = 1.27
_n = itertools.count()

PINS = {
    "Device:R": ["1", "2"], "Device:C": ["1", "2"], "Device:LED": ["1", "2"],
    "Connector_Generic:Conn_01x03": ["1", "2", "3"], "Connector_Generic:Conn_01x04": ["1", "2", "3", "4"],
    "MCU_Microchip_ATtiny:ATtiny85-20S": [str(i) for i in range(1, 9)],
}
LM358_UNITS = {1: ["1", "2", "3"], 2: ["5", "6", "7"], 3: ["4", "8"]}
PAPER = {"A5": (210, 148), "A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594),
         "A0": (1189, 841), "A": (279.4, 215.9), "B": (431.8, 279.4), "C": (558.8, 431.8),
         "D": (863.6, 558.8), "E": (1117.6, 863.6), "USLetter": (279.4, 215.9), "USLegal": (355.6, 215.9),
         "USLedger": (431.8, 279.4)}


# ----------------------------------------------------------------------------- independent oracles
def _fresh(work):
    return create_project(str(work / f"c{next(_n)}"), "t")["schematic"]


def _partition(sch) -> set:
    """The netlist as a set of pin sets (names ignored: a tidy may rename an unnamed net)."""
    return {frozenset(n["pins"]) for n in get_netlist(sch)["nets"]}


def _erc_errors(sch) -> set:
    return {d["type"] for d in run_erc(sch, max_items=1000)["details"] if d["severity"] == "error"}


def _lint_errors(sch) -> set:
    return {(i["kind"], i.get("ref") or i.get("label") or i.get("pin") or "")
            for i in lint_schematic(sch)["issues"] if i["severity"] == "error"}


def _graphics_box(lib, unit):
    """Body outline of a library symbol unit (library coordinates, Y up), pins left out."""
    pts = []
    for sub in S.find(lib, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", sub[1])
        if m and (int(m.group(1)) not in (0, unit) or int(m.group(2)) > 1):
            continue
        for g in sub:
            if not isinstance(g, list) or not g:
                continue
            if g[0] == "rectangle":
                pts += [(float(S.first(g, k)[1]), float(S.first(g, k)[2])) for k in ("start", "end")]
            elif g[0] in ("polyline", "bezier"):
                pts += [(float(xy[1]), float(xy[2])) for xy in S.find(S.first(g, "pts"), "xy")]
            elif g[0] == "circle":
                c, r = S.first(g, "center"), float(S.first(g, "radius")[1])
                pts += [(float(c[1]) - r, float(c[2]) - r), (float(c[1]) + r, float(c[2]) + r)]
            elif g[0] == "arc":
                pts += [(float(S.first(g, k)[1]), float(S.first(g, k)[2])) for k in ("start", "mid", "end")]
    return pts


def _bodies(sch_path) -> list:
    """(ref, unit, (x0, y0, x1, y1)) of every placed symbol's drawn body, in sheet coordinates."""
    sch = SC.Sch(sch_path)
    out = []
    for _, _, t in sch.placed():
        info = SC._sym_summary(t)
        pts = _graphics_box(sch.lib_symbol_tree(info["lib_id"]), info["unit"])
        if not pts:
            continue
        xy = [SC._xform(x, y, info["x_mm"], info["y_mm"], info["rotation_deg"], info["mirror"]) for x, y in pts]
        out.append((info["ref"], info["unit"], (min(p[0] for p in xy), min(p[1] for p in xy),
                                                max(p[0] for p in xy), max(p[1] for p in xy))))
    return out


def _overlap(a, b, eps=0.05) -> bool:
    return a[0] < b[2] - eps and b[0] < a[2] - eps and a[1] < b[3] - eps and b[1] < a[3] - eps


def _on_grid(v) -> bool:
    return abs(float(v) / GRID - round(float(v) / GRID)) < 0.01


def _paper(sch_path):
    m = re.search(r'\(paper "([^"]+)"( portrait)?', Path(sch_path).read_text(encoding="utf-8"))
    w, h = PAPER[m.group(1)]
    return (h, w) if m.group(2) else (w, h)


def _check_tidy_shape(sch):
    """Bodies apart, everything on the grid, everything inside the page border."""
    bodies = _bodies(sch)
    for (ra, ua, a), (rb, ub, b) in itertools.combinations(bodies, 2):
        assert not _overlap(a, b), f"{ra}/{ua} {a} overlaps {rb}/{ub} {b}"
    W, H = _paper(sch)
    for r, u, b in bodies:
        assert 10 - 1e-6 <= b[0] and b[2] <= W - 10 + 1e-6 and 10 - 1e-6 <= b[1] and b[3] <= H - 10 + 1e-6, \
            f"{r} body {b} outside the {W}x{H} page border"
    tree = SC.Sch(sch).tree
    for t in S.find(tree, "symbol"):
        at = S.first(t, "at")
        assert _on_grid(at[1]) and _on_grid(at[2]), f"symbol {SC._prop(t, 'Reference')} off grid at {at}"
    for w in S.find(tree, "wire"):
        for xy in S.find(S.first(w, "pts"), "xy"):
            assert _on_grid(xy[1]) and _on_grid(xy[2]), f"wire end off grid {xy}"
    for kind in ("label", "global_label", "hierarchical_label"):
        for lab in S.find(tree, kind):
            at = S.first(lab, "at")
            assert _on_grid(at[1]) and _on_grid(at[2]), f"{kind} {lab[1]} off grid {at}"


def _signature(sch):
    """What a reader sees of a sheet, without uuids: symbols, wires, labels, junctions, flags."""
    tree = SC.Sch(sch).tree
    syms = sorted((SC._prop(t, "Reference"), SC._sym_summary(t)["unit"], SC._sym_summary(t)["x_mm"],
                   SC._sym_summary(t)["y_mm"], SC._sym_summary(t)["rotation_deg"], SC._sym_summary(t)["mirror"],
                   SC._prop(t, "Value")) for t in S.find(tree, "symbol") if S.first(t, "lib_id"))
    wires = sorted(tuple(sorted((float(xy[1]), float(xy[2])) for xy in S.find(S.first(w, "pts"), "xy")))
                   for w in S.find(tree, "wire"))
    labels = sorted((k, str(l[1]), tuple(float(v) for v in S.first(l, "at")[1:]))
                    for k in ("label", "global_label", "hierarchical_label") for l in S.find(tree, k))
    pts = lambda h: sorted((float(S.first(j, "at")[1]), float(S.first(j, "at")[2])) for j in S.find(tree, h))
    paper = re.search(r"\(paper [^)]*\)", SC.Sch(sch).text).group(0)
    return syms, wires, labels, pts("junction"), pts("no_connect"), paper


# ----------------------------------------------------------------------------- generator
def _gen_sheet(rng):
    """A random sheet: R/C/LED, an ATtiny85 and/or LM358 units, connectors, wired with labels, power
    symbols, PWR_FLAGs, global labels, direct wires and no-connects. Leans to the hard cases: parts
    stacked pin on pin, two names on one pin, wires drawn across other parts, rotated/mirrored parts."""
    parts, ops, pins = [], [], []
    counters = {"R": 0, "C": 0, "D": 0, "J": 0, "U": 0}

    def at():
        return [round(rng.randint(16, 200) * GRID, 2), round(rng.randint(16, 130) * GRID, 2)]

    for _ in range(rng.randint(1, 7)):
        lib = rng.choice(["Device:R", "Device:R", "Device:C", "Device:LED"])
        pre = {"Device:R": "R", "Device:C": "C", "Device:LED": "D"}[lib]
        counters[pre] += 1
        ref = f"{pre}{counters[pre]}"
        op = {"op": "place", "lib_id": lib, "ref": ref, "at": at(), "rotation_deg": rng.choice([0, 0, 90, 180, 270])}
        if rng.random() < 0.15:
            op["mirror"] = rng.choice(["x", "y"])
        if parts and rng.random() < 0.2:  # stacked on the previous part: pins may touch
            prev = parts[-1]["at"]
            op["at"] = [prev[0], round(prev[1] + 7.62, 2)]
        parts.append(op)
        pins += [f"{ref}.{p}" for p in PINS[lib]]
    for _ in range(rng.choice([0, 1, 1, 2])):
        counters["J"] += 1
        lib = rng.choice(["Connector_Generic:Conn_01x03", "Connector_Generic:Conn_01x04"])
        ref = f"J{counters['J']}"
        parts.append({"op": "place", "lib_id": lib, "ref": ref, "at": at(), "rotation_deg": rng.choice([0, 0, 180])})
        pins += [f"{ref}.{p}" for p in PINS[lib]]
    ics = rng.choice([[], ["tiny"], ["opamp"], ["tiny", "opamp"]])
    for ic in ics:
        counters["U"] += 1
        ref = f"U{counters['U']}"
        if ic == "tiny":
            parts.append({"op": "place", "lib_id": "MCU_Microchip_ATtiny:ATtiny85-20S", "ref": ref, "at": at()})
            pins += [f"{ref}.{p}" for p in PINS["MCU_Microchip_ATtiny:ATtiny85-20S"]]
        else:
            for u in sorted(rng.sample([1, 2, 3], rng.randint(1, 3))):
                parts.append({"op": "place", "lib_id": "Amplifier_Operational:LM358", "ref": ref, "unit": u,
                              "at": at()})
                pins += [f"{ref}.{p}" for p in LM358_UNITS[u]]
    used, named = set(), {}
    for _ in range(rng.randint(0, 12)):
        kind = rng.choice(["label", "label", "power", "wire", "wire", "global", "flag", "nc"])
        p = rng.choice(pins)
        if kind == "label":
            # a pin labelled twice keeps its first name: a second name on the same point joins two
            # nets, and label_pin refuses that (tests/test_labels_one_point.py)
            ops.append({"op": "label", "pin": p, "net": named.setdefault(p, rng.choice(["A", "B", "SDA", "OUT"]))})
        elif kind == "global":
            ops.append({"op": "label", "pin": p, "net": named.setdefault(p, rng.choice(["A", "VIN_SENSE"])),
                        "kind": "global"})
        elif kind == "power":
            ops.append({"op": "connect", "pin": p, "net": rng.choice(["GND", "GND", "+5V", "+3V3"])})
        elif kind == "wire":
            q = rng.choice(pins)
            if q != p:
                ops.append({"op": "wire", "from": p, "to": q, "vertical_first": rng.random() < 0.5})
        elif kind == "flag":
            ops.append({"op": "power_flag", "pin": p})
        elif kind == "nc" and p not in used:
            ops.append({"op": "no_connect", "pin": p})
        used.add(p)
    return {"parts": parts, "ops": ops}


def _build(work, case):
    sch = _fresh(work)
    sch_apply(sch, case["parts"] + case["ops"], verify=False)
    return sch


# ----------------------------------------------------------------------------- tidy
def test_tidy_keeps_connectivity_and_is_tidy(work):
    """Same nets, no new ERC error types or lint errors, bodies apart, on grid, inside the page."""
    def f(case):
        sch = _build(work, case)
        before = (_partition(sch), _erc_errors(sch), _lint_errors(sch))
        out = M.tidy_schematic(sch, verify=False)  # the test is the oracle, not the tool's own check
        return sch, before, out

    def holds(case, out):
        sch, (nets0, erc0, lint0), res = out
        nets1 = _partition(sch)
        assert nets1 == nets0, f"nets changed: lost {nets0 - nets1}, gained {nets1 - nets0}"
        erc1 = _erc_errors(sch)
        assert erc1 <= erc0, f"new ERC error types {erc1 - erc0}"
        lint1 = _lint_errors(sch)
        assert lint1 <= lint0, f"new lint errors {lint1 - lint0}"
        _check_tidy_shape(sch)

    P.postcondition(f, _gen_sheet, holds, seeds=range(14))


def test_tidy_twice_changes_nothing(work):
    """A tidy sheet is a fixed point: the second tidy reports no change and the file reads the same."""
    def gen(rng):
        case = _gen_sheet(rng)
        return {"case": case, "sch": None}

    def act(system):
        if system["sch"] is None:
            system["sch"] = _build(work, system["case"])
        return M.tidy_schematic(system["sch"], verify=False)["changed"]

    def observe(system):
        return _signature(system["sch"])

    P.idempotent_in_place(act, gen, observe=observe, same_result=False, seeds=range(6))


def test_tidy_on_empty_and_trivial_sheets(work):
    """No symbols, or a lone part with nothing connected: tidy succeeds and keeps the netlist."""
    def gen(rng):
        return rng.choice([[], [{"op": "place", "lib_id": "Device:R", "ref": "R1", "at": [300.0, 300.0]}],
                           [{"op": "place", "lib_id": "power:GND", "at": [50.8, 50.8]}]])

    def f(ops):
        sch = _fresh(work)
        if ops:
            sch_apply(sch, ops, verify=False)
        nets0 = _partition(sch)
        M.tidy_schematic(sch)
        return sch, nets0

    def holds(ops, out):
        sch, nets0 = out
        assert _partition(sch) == nets0
        _check_tidy_shape(sch)

    P.postcondition(f, gen, holds, seeds=range(3))


def test_tidy_puts_passives_next_to_their_ic(work):
    """Readability: a resistor wired only to one IC pin ends up nearer that IC than any other part
    of the sheet's ICs, and connectors sit left or right of every IC (at the edges)."""
    def gen(rng):
        n = rng.randint(2, 5)
        parts = [{"op": "place", "lib_id": "MCU_Microchip_ATtiny:ATtiny85-20S", "ref": "U1", "at": at}
                 for at in [[rng.randint(20, 180) * GRID, rng.randint(20, 120) * GRID]]]
        parts += [{"op": "place", "lib_id": "Amplifier_Operational:LM358", "ref": "U2", "unit": 1,
                   "at": [rng.randint(20, 180) * GRID, rng.randint(20, 120) * GRID]}]
        parts += [{"op": "place", "lib_id": "Connector_Generic:Conn_01x04", "ref": "J1",
                   "at": [rng.randint(20, 180) * GRID, rng.randint(20, 120) * GRID]}]
        ops, owner = [], {}
        for i in range(1, n + 1):
            parts.append({"op": "place", "lib_id": "Device:R", "ref": f"R{i}",
                          "at": [rng.randint(20, 180) * GRID, rng.randint(20, 120) * GRID]})
            ic, pin = rng.choice([("U1", str(rng.choice([2, 3, 5, 6, 7]))), ("U2", rng.choice(["1", "2", "3"]))])
            ops.append({"op": "wire" if rng.random() < 0.5 else "label", "from": f"R{i}.1", "to": f"{ic}.{pin}"})
            owner[f"R{i}"] = ic
        for op in list(ops):  # labels need the same net on both ends
            if op["op"] == "label":
                net = f"N_{op['from'].replace('.', '_')}"
                ops.append({"op": "label", "pin": op.pop("to"), "net": net})
                op.update(pin=op.pop("from"), net=net)
        ops.append({"op": "label", "pin": "J1.1", "net": "IN"})
        if not any(o.get("pin") == "U1.2" for o in ops):   # a second name on a labelled pin is refused
            ops.append({"op": "label", "pin": "U1.2", "net": "IN"})
        return {"parts": parts, "ops": ops, "owner": owner}

    def f(case):
        sch = _build(work, case)
        M.tidy_schematic(sch, verify=False)
        return {r: b for r, u, b in _bodies(sch)}

    def holds(case, boxes):
        c = {r: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for r, b in boxes.items()}
        for r, ic in case["owner"].items():
            other = "U2" if ic == "U1" else "U1"
            assert math.dist(c[r], c[ic]) < math.dist(c[r], c[other]), \
                f"{r} (wired to {ic}) sits nearer {other}: {c[r]} vs {ic} {c[ic]}, {other} {c[other]}"
        j = boxes["J1"]
        for ic in ("U1", "U2"):
            u = boxes[ic]
            assert j[2] <= u[0] or j[0] >= u[2], f"connector J1 {j} not beside {ic} {u}"

    P.postcondition(f, gen, holds, seeds=range(4))


# ----------------------------------------------------------------------------- arrange
def test_arrange_symbols_keeps_connectivity(work):
    """Arranging some parts in a row / column / grid keeps the nets, puts them in that order without
    their bodies overlapping each other, and leaves every other symbol where it was."""
    def gen(rng):
        case = _gen_sheet(rng)
        refs = sorted({p["ref"] for p in case["parts"] if p["ref"][0] in "RCDJ"})
        if not refs:
            return P.SKIP
        pick = rng.sample(refs, rng.randint(1, len(refs)))
        return {**case, "refs": pick, "layout": rng.choice(["row", "column", "grid"]),
                "at": rng.choice([None, [25.4, 25.4], [101.6, 76.2]])}

    def f(case):
        sch = _build(work, case)
        nets0 = _partition(sch)
        others0 = {(r, u): b for r, u, b in _bodies(sch) if r not in case["refs"]}
        kw = {"x_mm": case["at"][0], "y_mm": case["at"][1]} if case["at"] else {}
        M.arrange_symbols(sch, case["refs"], layout=case["layout"], verify=False, **kw)
        return sch, nets0, others0

    def holds(case, out):
        sch, nets0, others0 = out
        nets1 = _partition(sch)
        assert nets1 == nets0, f"nets changed: lost {nets0 - nets1}, gained {nets1 - nets0}"
        bodies = _bodies(sch)
        mine = [(r, b) for r, u, b in bodies if r in case["refs"]]
        for (ra, a), (rb, b) in itertools.combinations(mine, 2):
            assert not _overlap(a, b), f"{ra} {a} overlaps {rb} {b}"
        others1 = {(r, u): b for r, u, b in bodies if r not in case["refs"] and not r.startswith("#")}
        for k, b in others1.items():
            assert others0[k] == b, f"{k} moved: {others0[k]} -> {b}"
        pos = {SC._sym_summary(t)["ref"]: SC._sym_summary(t) for _, _, t in SC.Sch(sch).placed()}
        seq = [pos[r] for r in case["refs"]]
        if case["layout"] == "row":
            assert len({s["y_mm"] for s in seq}) == 1 and [s["x_mm"] for s in seq] == sorted(s["x_mm"] for s in seq)
        elif case["layout"] == "column":
            assert len({s["x_mm"] for s in seq}) == 1 and [s["y_mm"] for s in seq] == sorted(s["y_mm"] for s in seq)
        for s in seq:
            assert _on_grid(s["x_mm"]) and _on_grid(s["y_mm"])

    P.postcondition(f, gen, holds, seeds=range(8))


# ----------------------------------------------------------------------------- untangle
def test_untangle_labels_frees_fields(work):
    """After untangle_labels no visible Reference/Value text sits on another symbol's body, the nets
    are the same, and running it again moves nothing."""
    def gen(rng):
        parts = []
        x0, y0 = rng.randint(30, 60) * GRID, rng.randint(30, 60) * GRID
        for i in range(rng.randint(2, 6)):  # a tight row: fields land on the neighbours' bodies
            parts.append({"op": "place", "lib_id": rng.choice(["Device:R", "Device:C", "Device:LED"]),
                          "at": [x0 + i * 2 * 2.54, y0], "rotation_deg": rng.choice([0, 90])})
        return {"parts": parts, "ops": []}

    def f(case):
        sch = _build(work, case)
        nets0 = _partition(sch)
        first = M.untangle_labels(sch)
        sig = _signature(sch)
        second = M.untangle_labels(sch)
        return sch, nets0, first, second, sig

    def holds(case, out):
        sch, nets0, first, second, sig = out
        assert _partition(sch) == nets0
        assert second["moved"] == 0 and _signature(sch) == sig, f"second run moved {second}"
        assert first["overlaps_left"] == 0 or first["overlaps_left"] <= first["overlaps_before"], first
        bodies = {(r, u): b for r, u, b in _bodies(sch)}
        for fld in M._visible_fields(SC.Sch(sch)):
            for (r, u), b in bodies.items():
                if r != fld["ref"]:
                    assert not _overlap(fld["box"], b, eps=0.2) or first["overlaps_left"], \
                        f"{fld['ref']} {fld['name']} {fld['box']} on {r} {b}"

    P.postcondition(f, gen, holds, seeds=range(5))


# ----------------------------------------------------------------------------- hostile input
def _gen_hostile(rng, work):
    kind = rng.choice(["missing", "dir", "empty", "garbage", "truncated", "sheet", "bus", "ok", "ok"])
    tool = rng.choice(["tidy", "arrange", "untangle"])
    d = work / f"h{next(_n)}"
    d.mkdir()
    p = d / "x.kicad_sch"
    if kind == "missing":
        pass
    elif kind == "dir":
        p.mkdir()
    elif kind == "empty":
        p.write_text("", encoding="utf-8")
    elif kind == "garbage":
        p.write_text(rng.choice(["(kicad_sch", "))((", "\x00\xff", "(kicad_sch (symbol (lib_id \"nope:x\") (at 1 2 0)))"]),
                     encoding="utf-8")
    else:
        sch = create_project(str(d), "t")["schematic"]
        sch_apply(sch, [{"op": "place", "lib_id": "Device:R", "ref": "R1", "at": [50.8, 50.8]},
                        {"op": "label", "pin": "R1.1", "net": "A"}], verify=False)
        if kind == "truncated":
            t = Path(sch).read_text(encoding="utf-8")
            Path(sch).write_text(t[: rng.randint(1, len(t) - 1)], encoding="utf-8")
        elif kind == "sheet":
            from kicad_mcp.hierarchy import add_sheet
            add_sheet(sch, "sub")
        elif kind == "bus":
            t = Path(sch).read_text(encoding="utf-8")
            Path(sch).write_text(t.replace("(sheet_instances", '(bus (pts (xy 10.16 10.16) (xy 20.32 10.16)) '
                                           '(stroke (width 0) (type default)) (uuid "b"))\n\t(sheet_instances', 1),
                                 encoding="utf-8")
        p = Path(sch)
    kw = rng.choice([{}, {"dry_run": True}, {"grow_paper": rng.choice([True, False, "yes", None])},
                     {"refs": rng.choice([[], ["R1"], ["R9"], "R1", None, [1, 2], ["R1", "R1"]]),
                      "layout": rng.choice(["row", "column", "grid", "diagonal", None, 3]),
                      "spacing_mm": rng.choice([2.54, 0, -5, 1e9, float("nan"), "x"]),
                      "columns": rng.choice([None, 0, -1, 2, 2.5])}])
    return tool, str(p), kw


def test_tools_never_crash_on_hostile_input(work):
    """Missing files, directories, garbage, truncated files, sheets with sub-sheets or buses, and
    nonsense arguments end in a clear ValueError/KeyError/FileNotFoundError/TypeError, never an
    IndexError or AttributeError from deep inside; and a refused call leaves the file unchanged."""
    def gen(rng):
        return _gen_hostile(rng, work)

    def f(case):
        tool, path, kw = case
        before = Path(path).read_bytes() if Path(path).is_file() else None
        try:
            if tool == "tidy":
                M.tidy_schematic(path, **{k: v for k, v in kw.items() if k in ("dry_run", "grow_paper")})
            elif tool == "arrange":
                M.arrange_symbols(path, kw.get("refs", ["R1"]), **{k: v for k, v in kw.items() if k != "refs"
                                                                   and k not in ("dry_run", "grow_paper")})
            else:
                M.untangle_labels(path)
        except ALLOWED:
            if before is not None:
                assert Path(path).read_bytes() == before, "a refused call changed the file"
            raise

    P.never_crashes(f, gen, allowed=ALLOWED, seeds=range(40))


def test_tidy_on_a_sheet_that_carries_two_names_on_one_point(work):
    """People open broken sheets. On the random sheets above, with a second label name written
    straight into the file on the point of a label that is there (the tools refuse to draw that):
    tidy does not crash, adds no such pair, and does not hide the short: the same pins stay
    joined, and both names are still on that net, either on one point again (then the drawing
    check names both) or apart on its wires, where KiCad's ERC reports two names on one net."""
    from kicad_mcp.sch_drawing_check import check_drawing
    from kicad_mcp.sch_labels import _LABEL_AT, labels_sharing_a_point

    def labels(sch):
        return [(m.group(2), float(m.group(3)), float(m.group(4)))
                for m in _LABEL_AT.finditer(Path(sch).read_text(encoding="utf-8"))]

    def shorts(sch):
        return sorted(tuple(n) for _, n in labels_sharing_a_point(Path(sch).read_text(encoding="utf-8")))

    def f(case):
        sch = _build(work, case)
        if not labels(sch):
            return None
        name, x, y = labels(sch)[0]
        s = SC.Sch(sch)
        s.insert(SC._label_block("local", "SHORTED", x, y, 0))
        s.save()
        before = (shorts(sch), _partition(sch))
        M.tidy_schematic(sch, verify=False)
        told = [i["what"] for i in check_drawing(sch)["issues"] if i["kind"] == "labels_on_one_point"]
        two = [d for d in run_erc(sch, max_items=1000)["details"] if d["type"] == "multiple_net_names"]
        return name, before, (shorts(sch), _partition(sch)), {n for n, _, _ in labels(sch)}, told, two

    def holds(case, out):
        if out is None:
            return True
        name, before, after, names, told, two = out
        assert len(before[0]) == 1 and "SHORTED" in before[0][0], before[0]
        assert set(after[0]) <= set(before[0]), f"pairs before {before[0]}, after {after[0]}"
        assert after[1] == before[1], "the tidy changed which pins are joined"
        assert {"SHORTED", name} <= names, f"a name of the shorted net is gone: {names}"
        assert len(told) == len(after[0])
        assert after[0] or any("SHORTED" in str(v) for v in two), f"the short is no longer told: {two}"
        return True

    P.postcondition(f, _gen_sheet, holds, seeds=range(10))
