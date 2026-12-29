"""Small mistakes that were put into the code and that no test saw: a figure, a sign or a limit each, on the way to a board. Each test here says which."""
from __future__ import annotations

import math
import re
from pathlib import Path

import pcbnew
import pytest

from kicad_mcp.app import forget, load, save
from kicad_mcp.checks import analog_check as A
from kicad_mcp.lib import custom_parts as CP
from kicad_mcp.pcb import board as B, diff_pairs as DP, pcb_extra as X, pour_vias as PV, routing as R, rules as RU
from kicad_mcp.pcb.pcb_models_stackup import set_stackup
from kicad_mcp.sim import hid_report as HID
from quality import properties as P

R0805 = "Resistor_SMD:R_0805_2012Metric"


def _mm(v) -> tuple[float, float]:
    return v.x / 1e6, v.y / 1e6


# ----------------------------------------------------------------------------- made footprints
def test_the_dot_is_at_pin_1(project):
    """Rows, SOICs, QFPs and free pad lists, pad 1 in any corner. Catches: the pin-1 dot on the other side, so the part is put on turned round."""
    def gen(rng):
        kind = rng.choice(["row", "dual", "quad", "free"])
        if kind == "free":
            pads = [(x, y) for x in (-3, 3) for y in (-2, 0, 2)]
            rng.shuffle(pads)
            return {"pads": [{"number": str(i + 1), "x_mm": x, "y_mm": y, "w_mm": 1, "h_mm": 1} for i, (x, y) in enumerate(pads)]}
        n = {"row": rng.randint(2, 9), "dual": 2 * rng.randint(2, 8), "quad": 4 * rng.randint(3, 8)}[kind]
        return {"pattern": {"kind": kind, "pins": n, "pitch_mm": 1.27, "pad_mm": [1.5, 0.6], **({} if kind == "row" else {"span_mm": 14 if kind == "quad" else 5.4})}}

    def dot(c):
        CP.create_footprint(project["project"], "DOT", **c, datasheet="x", overwrite=True)
        fp = pcbnew.FootprintLoad(str(next(Path(project["project"]).parent.glob("*.pretty"))), "DOT")
        dots = [_mm(g.GetCenter()) for g in fp.GraphicalItems() if g.GetLayer() == pcbnew.F_SilkS and g.GetShape() == pcbnew.SHAPE_T_CIRCLE]
        return dots, {p.GetNumber(): _mm(p.GetPosition()) for p in fp.Pads()}

    def holds(c, out):
        dots, pads = out
        assert len(dots) == 1, dots
        near = sorted((math.dist(dots[0], at), n) for n, at in pads.items())
        # a QFP's corner is as near to its last pad; nothing is nearer than pad 1
        assert dict((n, d) for d, n in near)["1"] <= near[0][0] + 1e-6, near[:3]
    P.postcondition(dot, gen, holds, seeds=range(40))


def test_a_made_pad_keeps_a_ring_of_copper(project):
    """Catches: a pad accepted with 0.0075 mm round its hole; the least ring here is 0.075 mm each side, and a right pad is not refused."""
    def made(c):
        try:
            CP.create_footprint(project["project"], "RING", pads=[{"number": "1", "x_mm": 0, "y_mm": 0, "w_mm": c["w"], "h_mm": c["h"], "drill_mm": c["drill"], "type": "tht", "shape": "oval"}],
                                datasheet="x", overwrite=True)
            return True
        except ValueError as e:
            assert "leave copper" in str(e), e
            return False

    def gen(rng):
        drill, ring = round(rng.uniform(0.3, 1.5), 2), rng.choice([-0.1, 0, 0.0075, 0.04, 0.07, 0.08, 0.15, 0.3])
        thin, other = round(drill + 2 * ring, 4), round(drill + 1, 2)
        return {"drill": drill, "ring": ring, **dict(zip(rng.sample(["w", "h"], 2), (thin, other)))}
    P.matches_reference(made, lambda c: c["ring"] >= 0.075, gen, seeds=range(40))


# ----------------------------------------------------------------------------- parts, tracks and vias on a board
def test_a_copied_part_has_no_nets(board):
    """Catches: the copy keeping the nets of the first, so that it joins them unasked."""
    B.place_footprint(board, R0805, "R1", "1k", 110, 110)
    R.assign_net(board, "IN", ["R1.1"])
    R.assign_net(board, "OUT", ["R1.2"])
    X.duplicate_footprint(board, "R1", "R2", dy_mm=5)
    forget(board)
    nets = {f"{f.GetReference()}.{p.GetNumber()}": p.GetNetname() for f in load(board).GetFootprints() for p in f.Pads()}
    assert nets == {"R1.1": "IN", "R1.2": "OUT", "R2.1": "", "R2.2": ""}


def test_a_pad_without_a_pin_loses_its_net_with_the_next_sync(project):
    """A resistor's symbol on a SOT-23: pad 3 has no pin. Catches: a net that somebody gave that pad staying on it for good, since KiCad's netlist
    has no word on it."""
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    from kicad_mcp.sch import schematic as SC
    sch, board = project["schematic"], project["board"]
    for i, y in enumerate((60, 90)):
        SC.add_symbol(sch, "Device:R", 100, y, ref=f"R{i + 1}", value="1k", footprint="Package_TO_SOT_SMD:SOT-23")
        SC.label_pin(sch, f"R{i + 1}.1", "IN")
    sync_pcb_from_schematic(sch, board)
    R.assign_net(board, "IN", ["R1.3"])
    sync_pcb_from_schematic(sch, board)
    forget(board)
    nets = {f"{f.GetReference()}.{p.GetNumber()}": p.GetNetname().lstrip("/") for f in load(board).GetFootprints() for p in f.Pads()}
    assert nets["R1.3"] == nets["R2.3"] == "" and nets["R1.1"] == nets["R2.1"] == "IN", nets


def test_stitching_vias_keep_the_clearance_that_was_asked_for(board):
    """Catches: the smaller of the clearance asked and 0.2 mm kept in place of the larger; no clearance at all where the board's own minimum is 0."""
    R.add_zone(board, "GND", layer="F.Cu", clearance_mm=0.1)         # else the pour's own gap keeps the vias off
    R.add_zone(board, "GND", layer="B.Cu", clearance_mm=0.1)
    clean = Path(board).read_bytes()
    near = []

    def run(c):
        Path(board).write_bytes(clean)
        forget(board)
        RU.set_design_rules(board, min_clearance_mm=c["board"])
        for x, layer in c["tracks"]:
            R.add_track(board, [[x, 105], [x, 135]], width_mm=0.25, layer=layer, net="SIG")
        out = X.add_stitching_vias(board, "GND", pitch_mm=3, clearance_mm=c["asked"], via_mm=0.6, drill_mm=0.3)
        forget(board)
        vias = [_mm(t.GetPosition()) for t in load(board).GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
        assert len(vias) == out["vias_added"] > 5
        return [abs(x - tx) - 0.3 - 0.125 for x, y in vias for tx, _ in c["tracks"] if 105 <= y <= 135]

    def holds(c, gaps):
        least = max(0.2, c["asked"] if c["asked"] is not None else c["board"])
        near.append(min(gaps) - least)
        assert min(gaps) >= least - 1e-3, (min(gaps), least)
    P.postcondition(run, lambda rng: {"board": rng.choice([0, 0.1]), "asked": rng.choice([None, None, 0.1, 0.6]),
                                      "tracks": [(rng.uniform(105, 145), rng.choice(["F.Cu", "B.Cu"])) for _ in range(6)]}, holds, seeds=range(16))
    assert min(near) < 0.15, "no via came near enough to a track to show anything"


def test_only_the_tracks_that_were_named_are_widened(board):
    """Catches: min_width_mm turned round, so that the wide tracks change and the thin ones stay; a net or a layer that isn't looked at."""
    def run(c):
        b = load(board)
        for t in list(b.GetTracks()):
            b.Remove(t)
        save(b, board)
        for i, (width, net, layer) in enumerate(c["tracks"]):
            R.add_track(board, [[105, 105 + 2 * i], [140, 105 + 2 * i]], width_mm=width, layer=layer, net=net)
        X.modify_tracks(board, net=c["net"], layer=c["layer"], width_mm=1.0, min_width_mm=c["below"])
        forget(board)
        return [w for _, w in sorted((t.GetStart().y, t.GetWidth() / 1e6) for t in load(board).GetTracks())]

    def gen(rng):
        return {"tracks": [(rng.choice([0.2, 0.3, 0.5, 0.8]), rng.choice(["A", "B"]), rng.choice(["F.Cu", "B.Cu"])) for _ in range(6)] + [(0.3, "A", "F.Cu")],
                "net": rng.choice([None, "A"]), "layer": rng.choice([None, "F.Cu"]), "below": rng.choice([None, 0.3, 0.5, 0.6])}
    P.matches_reference(run, lambda c: [1.0 if c["net"] in (None, n) and c["layer"] in (None, ly) and (c["below"] is None or w < c["below"]) else w for w, n, ly in c["tracks"]],
                        gen, eq=lambda a, b: a == pytest.approx(b), seeds=range(15))


def test_a_pair_is_judged_by_its_worse_half(board):
    """One half runs on alone. Catches: the uncoupled length taken from the better half, which is 0 here, so any stretch without its partner passes."""
    from test_diff_pairs import _gen_pair, _route

    def run(c):
        Path(board).with_suffix(".kicad_dru").unlink(missing_ok=True)
        b = load(board)
        for t in list(b.GetTracks()):
            b.Remove(t)
        save(b, board)
        _route(board, c)
        DP.define_diff_pair(board, c["p"], c["n"], c["w"], c["g"], max_uncoupled_mm=c["alone"])
        return any(p.startswith("uncoupled") for p in DP.check_diff_pairs(board)["pairs"][0]["problems"])
    P.matches_reference(run, lambda c: c["skew"] > c["alone"], lambda rng: {**_gen_pair(rng), "alone": rng.choice([0.2, 0.8, 1.7, 4.0])}, seeds=range(14))


def test_a_via_beside_a_pad_keeps_its_whole_ring_from_the_edge(board):
    """Catches: half of the via's ring forgotten at the board's edge (here 100 to 150 by 100 to 140 mm)."""
    RU.set_design_rules(board, min_copper_edge_clearance_mm=0.4)
    B.place_footprint(board, R0805, "R1", "1k", 125, 120)
    R.assign_net(board, "GND", ["R1.1"])

    def gen(rng):
        return {"via": rng.choice([0.5, 0.8, 1.2]), "from_edge": rng.uniform(0.1, 1.6), "side": rng.randrange(4), "along": rng.uniform(5, 35)}

    def ok(c):
        b = load(board)
        space = PV._Space(b, b.FindNet("GND").GetNetCode(), round(c["via"] * 1e6), 300_000)
        x, y = ((100 + c["from_edge"], 100 + c["along"]), (150 - c["from_edge"], 100 + c["along"]), (105 + c["along"], 100 + c["from_edge"]), (105 + c["along"], 140 - c["from_edge"]))[c["side"]]
        return space.via_ok(pcbnew.VECTOR2I_MM(x, y), [])

    def right(got, want):
        return want is None or got == want
    P.matches_reference(ok, lambda c: None if abs(c["from_edge"] - c["via"] / 2 - 0.4) < 0.01 else c["from_edge"] > c["via"] / 2 + 0.4, gen, eq=right, seeds=range(120))


def test_the_fabs_limits_are_those_of_the_heaviest_copper(board):
    """Catches: 2 oz outside and 1 oz inside held to the 1 oz limits, 0.09 mm in place of 0.15."""
    want = {1: 0.09, 2: 0.15}       # JLCPCB, four layers: least track and gap by copper weight

    def held(weights):
        set_stackup(board, copper_layers=4, copper_thickness_mm=0.035)
        forget(board)
        text = Path(board).read_text(encoding="utf-8")
        for name, oz in zip(("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"), weights):
            text, n = re.subn(rf'(\(layer "{re.escape(name)}"\s+\(type "copper"\)\s+\(thickness )[\d.]+', lambda m: f"{m[1]}{0.035 * oz:g}", text)
            assert n == 1, name
        Path(board).write_text(text, encoding="utf-8")
        forget(board)
        return RU.fab_limits(board, "jlcpcb")[0]["min_track_width_mm"]
    P.matches_reference(held, lambda w: want[max(w)], lambda rng: [rng.choice([1, 1, 2]) for _ in range(4)], seeds=range(12))


# ----------------------------------------------------------------------------- figures
def test_the_corner_is_found_wherever_it_is_in_the_sweep():
    """A first-order high-pass and low-pass with the corner anywhere from the first to the last two points. Catches: a corner between the sweep's first
    two points given as inf."""
    fs = [10 ** (k / 20) for k in range(0, 121)]        # 1 Hz to 1 MHz, 20 a decade

    def gen(rng):
        kind = rng.choice(["high", "low"])
        return {"kind": kind, "corner": 10 ** (rng.choice([rng.uniform(0.026, 0.05), rng.uniform(0.05, 5.8)]) if kind == "high" else rng.choice([rng.uniform(5.95, 5.99), rng.uniform(0.3, 5.9)]))}

    def f3(c):
        h = [(1j * f / c["corner"]) / (1 + 1j * f / c["corner"]) if c["kind"] == "high" else 1 / (1 + 1j * f / c["corner"]) for f in fs]
        return A.response(fs, h, {"passband": fs[-1] if c["kind"] == "high" else fs[0]})["f3db"]

    def corner(c):
        """Where it is 3 dB (not half the power, 3.0103) under its value at the passband."""
        at = fs[-1] if c["kind"] == "high" else fs[0]
        level = 10 ** -0.3 / (1 + (c["corner"] / at if c["kind"] == "high" else at / c["corner"]) ** 2)
        r = math.sqrt(1 / level - 1)
        return c["corner"] / r if c["kind"] == "high" else c["corner"] * r
    P.matches_reference(f3, corner, gen, eq=lambda a, b: a == pytest.approx(b, rel=0.03), seeds=range(120))


def test_pushed_settings_of_a_report_come_back_with_pop():
    """Random descriptors whose global items are pushed and popped, against a stack kept here (HID 1.11, 6.2.2.7). Catches: a Push that doesn't keep the
    state, or keeps one that later items change, so that every field after the Pop lies at the wrong bits."""
    def gen(rng):
        out, depth = [("size", 8), ("count", 1)], 0
        for _ in range(rng.randint(4, 14)):
            what = rng.choice(["size", "count", "field", "field", "push"] + ["pop"] * bool(depth))
            depth += (what == "push") - (what == "pop")
            out.append((what, rng.randint(1, 16) if what == "size" else rng.randint(1, 3)))
        return [*out, ("field", 0)]

    def fields(items):
        desc = b"\x05\x09\x15\x00\x25\x01"
        for what, n in items:
            desc += {"size": bytes([0x75, n]), "count": bytes([0x95, n]), "field": b"\x09\x01\x81\x02", "push": b"\xa4", "pop": b"\xb4"}[what]
        return [(f["bit"], f["size"]) for f in HID.parse(desc)["input"]]

    def ref(items):
        now, stack, at, out = {}, [], 0, []
        for what, n in items:
            if what == "push":
                stack.append(dict(now))
            elif what == "pop":
                now = stack.pop()
            elif what == "field":
                for _ in range(now["count"]):
                    out.append((at, now["size"]))
                    at += now["size"]
            else:
                now[what] = n
        return out
    P.matches_reference(fields, ref, gen, seeds=range(150))


# ----------------------------------------------------------------------------- the circuit checks
def test_a_part_added_to_one_check_is_not_on_the_next():
    """Catches: the cached netlist shared between checks, so a part one check adds (as test_circuit_props does, or a what-if) quietly sits on every
    board built after it. No ngspice, so it is here."""
    import test_circuit_props as T
    from kicad_mcp.checks.design_check import load_intent
    T._clamp_board(vbr=5.6, clamp=[[5.0, 6.3]])
    sch = str(T.BOARD / "gamepad.kicad_sch")
    B = T.C.Board(sch, load_intent(T._intent(), sch))
    assert "D99" not in B.parts and "D99" not in B.models
