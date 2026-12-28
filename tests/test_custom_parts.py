"""Every generated footprint and symbol is one KiCad can use as it stands: footprints load, keep
every pad inside the courtyard and no two pads touching; symbols put every pin on the grid,
outside the body, with no two pins on the same spot.

create_footprint and create_symbol take free-form pad and pin lists, so the hard cases (tight
pitches, rotated quad pads, thermal pads, one-sided symbols, long pin names) are where a wrong
courtyard or a shorted pad would slip through to a fab order. Which pad is where, and which pin, is
held against KiCad's own library and against the numbering rules written out here: a part numbered
backwards has as many pads as a right one.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.lib import custom_parts as CP
from kicad_mcp.app import load_footprint

ALLOWED = (ValueError,)
TYPES = ["input", "output", "bidirectional", "passive", "power_in", "power_out", "open_collector", "no_connect"]


# ----------------------------------------------------------------------------- footprints
def _gen_pattern(rng):
    kind = rng.choice(["row", "dual", "quad"])
    pitch = rng.choice([0.4, 0.5, 0.65, 0.8, 1.0, 1.27, 2.0, 2.54])
    tht = kind != "quad" and rng.random() < 0.4
    pins = {"row": rng.randint(1, 40), "dual": 2 * rng.randint(1, 24), "quad": 4 * rng.randint(1, 16)}[kind]
    # pad width across the pitch: mostly fits, sometimes too wide (the tool must refuse that)
    across = pitch * rng.choice([0.45, 0.55, 0.6, 0.7, 1.1])
    along = rng.choice([0.6, 1.0, 1.5, 2.0])
    pat = {"kind": kind, "pins": pins, "pitch_mm": pitch, "pad_mm": [along, across] if kind != "row" else [across, across]}
    if kind == "dual":
        pat["pad_mm"] = [along, across]
        pat["span_mm"] = rng.choice([3.0, 5.4, 7.62, 10.16])
    if kind == "quad":
        pat["span_mm"] = max(pins / 4 * pitch + 2, rng.choice([3.0, 5.0, 7.0, 12.0]))
        if rng.random() < 0.5:
            t = round(pat["span_mm"] - along - 1.0, 2)
            pat["thermal_pad_mm"] = [t, t] if t > 0.5 else [0.5, 0.5]
    if tht:
        pat["pad_mm"] = [max(across, 1.0)] * 2
        pat["drill_mm"] = round(pat["pad_mm"][0] * rng.choice([0.4, 0.6]), 2)
        pat["pitch_mm"] = max(pitch, 2.0)
    return pat


def _bbox(item):
    b = item.GetBoundingBox()
    return b.GetLeft(), b.GetTop(), b.GetRight(), b.GetBottom()


def test_generated_footprints_are_usable(project):
    proj = project["project"]

    def f(pat):
        try:
            return CP.create_footprint(proj, "GEN", pattern=pat, overwrite=True)
        except ALLOWED as e:
            return e

    def holds(pat, out):
        if isinstance(out, Exception):
            assert "overlap" in str(out) or "drill" in str(out), f"refused for an unexpected reason: {out}"
            return
        fp = load_footprint(out["footprint"], project_dir=None or __import__("pathlib").Path(proj).parent)
        fp.SetPosition(pcbnew.VECTOR2I(0, 0))
        pads = list(fp.Pads())
        want = pat["pins"] + (1 if pat.get("thermal_pad_mm") else 0)
        assert len(pads) == want, f"{len(pads)} pads, wanted {want}"
        cy = fp.GetCourtyard(pcbnew.F_CrtYd)
        assert cy.OutlineCount(), "no courtyard"
        cl, ct, cr, cb = (lambda b: (b.GetLeft(), b.GetTop(), b.GetRight(), b.GetBottom()))(cy.BBox())
        boxes = []
        for p in pads:
            l, t, r, b = _bbox(p)
            assert cl <= l and ct <= t and r <= cr and b <= cb, f"pad {p.GetNumber()} sticks out of the courtyard"
            boxes.append((p.GetNumber(), l, t, r, b))
        for i, (n1, l1, t1, r1, b1) in enumerate(boxes):
            for n2, l2, t2, r2, b2 in boxes[i + 1:]:
                assert r1 <= l2 or r2 <= l1 or b1 <= t2 or b2 <= t1, f"pads {n1} and {n2} overlap"

    P.postcondition(f, _gen_pattern, holds, seeds=range(60))


def test_footprint_refuses_hostile_input(project):
    proj = project["project"]
    bad = [None, {}, {"kind": "hex", "pins": 4}, {"kind": "dual", "pins": 3}, {"kind": "quad", "pins": 6},
           {"kind": "row", "pins": 0}, {"kind": "row", "pins": 10 ** 6}, {"kind": "row", "pins": 2, "pad_mm": [0, 0]},
           {"kind": "row", "pins": 2, "pad_mm": [1, 1], "drill_mm": 5}, {"kind": "row", "pins": 2, "pitch_mm": "x"}]

    def f(pat):
        CP.create_footprint(proj, "BAD", pattern=pat, overwrite=True)

    P.never_crashes(f, lambda rng: rng.choice(bad), allowed=ALLOWED, seeds=range(40))


def _pad_map(fp, centred=True):
    """{number: (x, y, width, height, hole, round or not)} of every copper pad in mm, from the middle of them all;
    width and height as they lie on the board, so a pad turned by 90 degrees and one drawn upright compare."""
    fp.SetPosition(pcbnew.VECTOR2I(0, 0))
    pads = [p for p in fp.Pads() if p.IsOnCopperLayer()]
    at = [p.GetPosition() for p in pads]
    cx = (min(q.x for q in at) + max(q.x for q in at)) / 2 if centred else 0
    cy = (min(q.y for q in at) + max(q.y for q in at)) / 2 if centred else 0
    out = {}
    for p, q in zip(pads, at):
        size, upright = p.GetSize(pcbnew.F_Cu), round(p.GetOrientationDegrees()) % 180 == 0
        w, h = (size.x, size.y) if upright else (size.y, size.x)
        assert p.GetNumber() not in out, f"two pads {p.GetNumber()}"
        out[p.GetNumber()] = tuple(round(v / 1e6, 3) for v in (q.x - cx, q.y - cy, w, h, p.GetDrillSize().x)) \
            + (p.GetShape(pcbnew.F_Cu) in (pcbnew.PAD_SHAPE_CIRCLE, pcbnew.PAD_SHAPE_OVAL),)
    return out


def _made(proj, **kw):
    out = CP.create_footprint(proj, "SAME", overwrite=True, **kw)
    return load_footprint(out["footprint"], project_dir=Path(proj).parent)


# pins, pitch: from the package's name; the two rows' distance and the pads' size: from KiCad's footprint of it
PACKAGES = [
    ("Package_DIP:DIP-8_W7.62mm", "dual", 8, 2.54), ("Package_DIP:DIP-40_W15.24mm", "dual", 40, 2.54),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "dual", 8, 1.27), ("Package_SO:SOIC-16W_7.5x10.3mm_P1.27mm", "dual", 16, 1.27),
    ("Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm", "dual", 20, 0.65), ("Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.29x3mm", "dual", 8, 1.27),
    ("Package_QFP:LQFP-48_7x7mm_P0.5mm", "quad", 48, 0.5), ("Package_QFP:LQFP-100_14x14mm_P0.5mm", "quad", 100, 0.5),
    ("Package_DFN_QFN:QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm", "quad", 16, 0.5), ("Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm", "quad", 32, 0.5),
    ("Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical", "row", 6, 2.54)]


def test_patterns_put_every_pad_where_kicads_own_footprint_has_it(project):
    """Each pattern against KiCad's footprint of the same package, pad by pad: number, place, size as it lies, hole,
    and pad 1 of a part with leads told from the round others. Catches: one side numbered downwards, rows swapped, a quad started at
    the wrong corner or numbered clockwise, a turned pad's width and length swapped, the exposed pad's number."""
    def check(c):
        lib, kind, pins, pitch = c
        want = _pad_map(load_footprint(lib))
        one = want["1"]
        pat = {"kind": kind, "pins": pins, "pitch_mm": pitch, "pad_mm": [one[2], one[3]]}
        if kind != "row":
            pat["span_mm"] = -2 * one[0]
        if one[4]:
            pat["drill_mm"] = one[4]
        if str(pins + 1) in want:
            pat["thermal_pad_mm"] = list(want[str(pins + 1)][2:4])
        got = _pad_map(_made(project["project"], pattern=pat), centred=False)     # the tool's own middle is its origin
        assert got.keys() == want.keys(), sorted(got.keys() ^ want.keys())
        for n, w in want.items():
            assert all(abs(a - b) < 0.002 for a, b in zip(got[n], w)), f"{lib} pad {n}: {got[n]}, KiCad has {w}"

    for package in PACKAGES:
        check(package)


def test_patterns_are_numbered_anticlockwise_from_the_top_left(project):
    """The numbering rule itself, for sizes no library has: seen from above, pin 1 is at the top left, the numbers run
    down that side and anticlockwise round the part (a row: downwards), one pitch from a pin to the next on its side."""
    def gen(rng):
        kind = rng.choice(["row", "dual", "quad"])
        side = rng.randint(1, 12)
        return {"kind": kind, "pins": side * {"row": 1, "dual": 2, "quad": 4}[kind], "pitch_mm": rng.choice([0.5, 0.8, 1.27]),
                "span_mm": 20.0, "pad_mm": [0.9, 0.3]}

    def check(pat):
        pads = _pad_map(_made(project["project"], pattern=pat), centred=False)
        n, pitch, half = pat["pins"], pat["pitch_mm"], pat["span_mm"] / 2
        side = n // {"row": 1, "dual": 2, "quad": 4}[pat["kind"]]
        along = [(i - (side - 1) / 2) * pitch for i in range(side)]        # from the first pin of a side to its last
        left = [(-half if pat["kind"] != "row" else 0.0, a) for a in along]         # y grows downwards
        want = {"row": left, "dual": left + [(half, -a) for a in along],
                "quad": left + [(a, half) for a in along] + [(half, -a) for a in along] + [(-a, -half) for a in along]}[pat["kind"]]
        assert len(pads) == n
        for i, w in enumerate(want):
            assert math.dist(pads[str(i + 1)][:2], w) < 0.002, f"pin {i + 1} of {n}: {pads[str(i + 1)][:2]}, not {w}"

    P.for_all(gen, check, seeds=range(40))


def test_pads_come_out_as_they_were_given(project):
    """Pads given one by one, as for a BGA (the balls KiCad's own footprint has, letters for rows) and for a mix of
    turned pads, slots and holes without copper: each keeps its number, place, size, turn, hole and shape.
    Catches: x and y or width and height swapped, a pad turned the wrong way, balls taken for a grid of numbers."""
    proj = project["project"]
    lib = load_footprint("Package_BGA:BGA-100_11.0x11.0mm_Layout10x10_P1.0mm_Ball0.5mm_Pad0.4mm_NSMD")
    balls = _pad_map(lib)
    assert len(balls) == 100 and balls["A1"][0] < 0 and balls["A1"][1] < 0 and balls["B1"][1] > balls["A1"][1]
    made = _pad_map(_made(proj, pads=[{"number": n, "x_mm": b[0], "y_mm": b[1], "w_mm": b[2], "h_mm": b[3], "shape": "circle"}
                                      for n, b in balls.items()]), centred=False)
    assert made == balls
    shapes = {"rect": pcbnew.PAD_SHAPE_RECT, "roundrect": pcbnew.PAD_SHAPE_ROUNDRECT, "circle": pcbnew.PAD_SHAPE_CIRCLE,
              "oval": pcbnew.PAD_SHAPE_OVAL}
    kinds = {"smd": pcbnew.PAD_ATTRIB_SMD, "tht": pcbnew.PAD_ATTRIB_PTH, "npth": pcbnew.PAD_ATTRIB_NPTH}

    def gen(rng):
        pads = []
        for i in range(rng.randint(1, 8)):
            t = rng.choice(["smd", "tht", "npth"])
            w, h = rng.choice([1.0, 1.4, 2.2]), rng.choice([1.0, 1.6])
            p = {"number": str(i + 2), "x_mm": 4.0 * i, "y_mm": rng.choice([-3.5, 0.25, 7.0]), "w_mm": w, "h_mm": h, "type": t,
                 "shape": rng.choice(sorted(shapes)), "rot": rng.choice([0, 30, 90, 200])}
            pads.append(p | ({"drill_mm": 0.6} if t != "smd" else {}))
        return pads

    def check(pads):
        fp = _made(proj, pads=pads)
        fp.SetPosition(pcbnew.VECTOR2I(0, 0))
        got = {round(p.GetPosition().x / 1e6, 3): p for p in fp.Pads()}
        for w in pads:
            p = got[w["x_mm"]]
            size = p.GetSize(pcbnew.F_Cu)
            assert p.GetNumber() == ("" if w["type"] == "npth" else w["number"]) and p.GetAttribute() == kinds[w["type"]], w
            assert abs(p.GetPosition().y / 1e6 - w["y_mm"]) < 1e-3 and abs(p.GetDrillSize().x / 1e6 - w.get("drill_mm", 0)) < 1e-3, w
            assert abs(size.x / 1e6 - w["w_mm"]) < 1e-3 and p.GetShape(pcbnew.F_Cu) == shapes[w["shape"]], w
            assert w["shape"] == "circle" or abs(size.y / 1e6 - w["h_mm"]) < 1e-3, w
            assert abs((p.GetOrientationDegrees() - w["rot"] + 180) % 360 - 180) < 1e-3, (w, p.GetOrientationDegrees())
            layers = p.GetLayerSet()
            assert (layers.Contains(pcbnew.F_Paste), layers.Contains(pcbnew.B_Cu)) == (w["type"] == "smd", w["type"] != "smd"), w
            assert layers.Contains(pcbnew.F_Mask), w

    P.for_all(gen, check, seeds=range(30))


# ----------------------------------------------------------------------------- symbols
def _gen_pins(rng):
    n = rng.randint(1, 60)
    names = ["VCC", "GND", "SDA", "SCL", "EN", "OUT", "IN", "~{RESET}", "VERY_LONG_PIN_NAME_" * rng.randint(0, 2) + "X", ""]
    pins = []
    for i in range(n):
        p = {"number": str(i + 1), "name": rng.choice(names), "type": rng.choice(TYPES)}
        if rng.random() < 0.5:
            p["side"] = rng.choice(["left", "right", "top", "bottom"])
        pins.append(p)
    return pins


def test_generated_symbols_are_usable(project):
    from kicad_mcp.sch import schematic as SC
    proj, sch = project["project"], project["schematic"]
    n = [0]

    def f(pins):
        n[0] += 1
        sy = CP.create_symbol(proj, f"GEN{n[0]}", pins)
        return SC.add_symbol(sch, sy["lib_id"], 101.6, 101.6), sy

    def holds(pins, out):
        placed, sy = out
        got = placed["pins"]
        assert len(got) == len(pins), f"{len(got)} pins placed, {len(pins)} defined"
        spots = set()
        at = {p["pin"].split(".", 1)[1]: (p["x_mm"], p["y_mm"]) for p in got}
        for side, along in (("left", 1), ("right", 1), ("top", 0), ("bottom", 0)):      # as listed: downwards, rightwards
            row = [at[p["number"]][along] for p in pins if p.get("side") == side]
            assert row == sorted(row), f"{side} pins out of order: {row}"
        for p in got:
            for v in (p["x_mm"], p["y_mm"]):
                assert abs(v / 1.27 - round(v / 1.27)) < 1e-6, f"pin {p['pin']} off grid at {v}"
            spot = (round(p["x_mm"], 3), round(p["y_mm"], 3))
            assert spot not in spots, f"two pins at {spot}"
            spots.add(spot)
            w, h = sy["size_mm"]
            dx, dy = abs(p["x_mm"] - 101.6), abs(p["y_mm"] - 101.6)
            assert dx > w / 2 or dy > h / 2, f"pin {p['pin']} end inside the body"
        SC.delete_symbol(sch, placed["ref"])

    P.postcondition(f, _gen_pins, holds, seeds=range(40))


def test_symbol_pins_are_drawn_where_the_list_says(project):
    """Pin by pin in the library file: number, name and type stay together, the sides asked for hold, each side runs in
    the list's order (left and right downwards, top and bottom to the right) 2.54 mm apart, and each pin points at the
    box and ends on it. Without a side: supplies on top, grounds at the bottom, outputs right, the rest left.
    Catches: a side numbered backwards, left and right swapped, names shifted by one pin, a pin pointing outwards."""
    proj, n = project["project"], [0]
    outward = {"left": (0, (-1, 0)), "right": (180, (1, 0)), "top": (270, (0, 1)), "bottom": (90, (0, -1))}     # y up here
    pin_re = re.compile(r'\(pin (\w+) line \(at (\S+) (\S+) (\d+)\) \(length ([\d.]+)\)\s*\(name "([^"]*)".*?\(number "([^"]*)"', re.S)
    box_re = re.compile(r"\(rectangle \(start (\S+) (\S+)\) \(end (\S+) (\S+)\)")

    def side_of(p):
        if p.get("side"):
            return p["side"]
        if p["name"] == "GND":
            return "bottom"
        if p["type"] in ("power_in", "power_out") or p["name"] == "VCC":
            return "top"
        return "right" if p["type"] in ("output", "open_collector") else "left"

    def check(pins):
        n[0] += 1
        out = CP.create_symbol(proj, f"PINS{n[0]}", pins)
        text = Path(out["file"]).read_text(encoding="utf-8").split(f'(symbol "PINS{n[0]}"', 1)[1]
        got = [(m[6], m[5], m[0], float(m[1]), float(m[2]), int(m[3]), float(m[4])) for m in pin_re.findall(text)]
        got = {g[0]: g for g in got}
        assert len(got) == len(pins)
        x0, y0, x1, y1 = map(float, box_re.search(text).groups())
        edge = {"left": x0, "right": x1, "top": y0, "bottom": y1}
        assert x0 < x1 and y0 > y1
        last = {}
        for p in pins:
            num, name, typ, x, y, ang, length = got[p["number"]]
            side = side_of(p)
            want, (ox, oy) = outward[side]
            assert (name, typ, ang) == (p["name"] or "~", p["type"], want), (p, got[p["number"]])
            assert abs((x if ox else y) - edge[side] - (ox + oy) * length) < 1e-6, f"pin {num} does not end on the box"
            along = -y if ox else x
            if side in last:
                assert abs(along - last[side] - 2.54) < 1e-6, f"pin {num} on the {side}: {along} after {last[side]}"
            last[side] = along

    P.for_all(_gen_pins, check, seeds=range(40))
