"""Every generated footprint and symbol is one KiCad can use as it stands: footprints load, keep
every pad inside the courtyard and no two pads touching; symbols put every pin on the grid,
outside the body, with no two pins on the same spot.

create_footprint and create_symbol take free-form pad and pin lists, so the hard cases (tight
pitches, rotated quad pads, thermal pads, one-sided symbols, long pin names) are where a wrong
courtyard or a shorted pad would slip through to a fab order.
"""
from __future__ import annotations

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
