"""Schematic tools leave a readable sheet: a reused sub-sheet gets each port label once, power
symbols never land on each other (pins side by side share one symbol or get their own clear spot),
a PWR_FLAG never sits on another symbol, and a part's reference and value never cover its body,
each other, or another part's text, in any rotation or mirror. Electrically nothing changes:
every pin ends up on exactly the rail it was given.

Found by building an original 3-phase motor controller with the tools: a half-bridge sheet used
three times had every port label three times over, an STM32's VDD pins got "+3V3+3V3+3V3", and
rotated resistors printed "10R1" (value on top of reference, both on the body).

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py).
"""
from __future__ import annotations

import itertools
import re
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import hierarchy as H
from kicad_mcp.sch import sch_router as R
from kicad_mcp.sch import schematic as SC
from kicad_mcp.kicad import sexpr as S
from kicad_mcp.checks.cli_tools import run_erc
from kicad_mcp.design.project import create_project
from kicad_mcp.design.sync import get_netlist

ALLOWED = (ValueError, KeyError, FileNotFoundError)
_n = itertools.count()


def _fresh(work):
    return create_project(str(work / f"n{next(_n)}"), "t")["schematic"]


# ----------------------------------------------------------------------------- geometry of what is drawn
def _font(prop) -> float:
    eff = S.first(prop, "effects")
    f = S.first(eff, "font") if eff else None
    size = S.first(f, "size") if f else None
    return float(size[1]) if size else 1.27


def _hidden(prop) -> bool:
    eff = S.first(prop, "effects")
    h = S.first(eff, "hide") if eff else None
    return bool(h and (len(h) == 1 or str(h[1]) == "yes")) or bool(S.first(prop, "hide"))


def _text_boxes(sch) -> list[tuple]:
    """(owner ref, field, box) for every visible Reference / Value, as KiCad draws it: the stored
    text angle is relative to the symbol (a symbol turned 90/270 flips it), text centred unless
    justified."""
    out = []
    tree = S.parse(Path(sch).read_text(encoding="utf-8"))
    for sym in S.find(tree, "symbol"):
        if not S.first(sym, "lib_id"):
            continue
        at = S.first(sym, "at")
        rot = round(float(at[3]) if len(at) > 3 else 0) % 360
        ref = next((str(p[2]) for p in S.find(sym, "property") if p[1] == "Reference"), "?")
        for p in S.find(sym, "property"):
            if p[1] not in ("Reference", "Value") or _hidden(p) or not str(p[2]):
                continue
            pat = S.first(p, "at")
            x, y = float(pat[1]), float(pat[2])
            ang = round(float(pat[3]) if len(pat) > 3 else 0) % 180
            if rot in (90, 270):
                ang = 90 - ang
            size = _font(p)
            w, h = len(str(p[2])) * size * 0.72, size
            eff = S.first(p, "effects")
            just = {str(t) for j in (S.find(eff, "justify") if eff else []) for t in j[1:]}
            if ang == 0:
                x0 = x if "left" in just else x - w if "right" in just else x - w / 2
                y0 = y - h if "bottom" in just else y if "top" in just else y - h / 2
                box = (x0, y0, x0 + w, y0 + h)
            else:  # vertical text: length along y
                box = (x - h / 2, y - w / 2, x + h / 2, y + w / 2)
            out.append((ref, p[1], box))
    return out


def _overlap(a, b, gap=0.0) -> bool:
    return a[0] < b[2] - gap and b[0] < a[2] - gap and a[1] < b[3] - gap and b[1] < a[3] - gap


def _shape_boxes(sch) -> list[tuple]:
    """(ref, box) of every drawn body shape, lines thickened a little so text across them counts."""
    out = []
    for ref, bs in R.body_boxes(sch).items():
        for l, t, r, b in bs:
            out.append((ref, (l - 0.2, t - 0.2, r + 0.2, b + 0.2)))
    return out


def _power_boxes(sch) -> dict:
    """#PWR / #FLG ref -> the boxes of its drawn body pieces and its value text. Pieces, not one
    box round them all: a supply's text sits above its body, and the empty corner of a union box
    is not something two symbols can collide in."""
    boxes: dict = {}
    for ref, box in _shape_boxes(sch):
        if ref.startswith("#"):
            boxes.setdefault(ref, []).append(box)
    for ref, field, box in _text_boxes(sch):
        if ref.startswith("#"):
            boxes.setdefault(ref, []).append(box)
    return boxes


def _hits(pieces_a, pieces_b, pad=0.05) -> bool:
    return any(_overlap(a, b, pad) for a in pieces_a for b in pieces_b)


# ----------------------------------------------------------------------------- 1. reused sheet ports
def test_reused_sheet_gets_each_port_label_once(work):
    def run(c):
        root = _fresh(work)
        for i in range(c["copies"]):
            H.add_sheet(root, f"S{i}", 50.8 + 45.72 * i, 50.8, file="cell.kicad_sch")
        child = str(Path(root).parent / "cell.kicad_sch")
        r = SC.add_symbol(child, "Device:R", 101.6, 76.2, rotation_deg=c["rot"])["ref"]
        for i in range(c["copies"]):
            for name, pin in (("IN", f"{r}.1"), ("OUT", f"{r}.2")):
                H.add_sheet_pin(root, f"S{i}", name, "bidirectional", "left" if name == "IN" else "right",
                                child_pin=pin)
        return root, child, r

    def holds(c, res):
        root, child, r = res
        text = Path(child).read_text(encoding="utf-8")
        for name in ("IN", "OUT"):
            n = len(re.findall(r'\(hierarchical_label ' + re.escape(S.q(name)) + r"\s", text))
            assert n == 1, f"{n} labels {name!r} in the shared sheet after {c['copies']} copies"
        erc = run_erc(root)
        bad = [d for d in erc.get("details", []) if d["type"] in ("hier_label_mismatch", "label_dangling",
                                                                 "multiple_net_names", "pin_not_connected")
               and "Sheet" not in str(d.get("items"))]
        assert not bad, bad
        return True

    P.postcondition(run, lambda rng: {"copies": rng.choice([2, 3]), "rot": rng.choice([0, 90, 180, 270])},
                    holds, seeds=range(4))


def test_reused_sheet_port_on_another_pin_is_refused(work):
    root = _fresh(work)
    for i in range(2):
        H.add_sheet(root, f"S{i}", 50.8 + 45.72 * i, 50.8, file="cell.kicad_sch")
    child = str(Path(root).parent / "cell.kicad_sch")
    r = SC.add_symbol(child, "Device:R", 101.6, 76.2)["ref"]
    H.add_sheet_pin(root, "S0", "IN", child_pin=f"{r}.1")
    before = Path(child).read_text(encoding="utf-8")
    P.never_crashes(lambda pin: H.add_sheet_pin(root, "S1", "IN", child_pin=pin),
                    lambda rng: f"{r}.2", allowed=ALLOWED, seeds=range(1))
    assert Path(child).read_text(encoding="utf-8") == before, "the shared sheet changed"
    try:
        H.add_sheet_pin(root, "S1", "IN", child_pin=f"{r}.2")
    except ValueError as e:
        assert "IN" in str(e) and f"{r}.1" in str(e), f"the refusal should say where IN already is: {e}"
    else:
        raise AssertionError("IN is already on R.1 in the shared sheet; putting it on R.2 must be refused")


# ----------------------------------------------------------------------------- 2. power symbols
PARTS = ["MCU_ST_STM32G4:STM32G431CBTx", "Driver_FET:IR2104", "Regulator_Linear:AP2112K-3.3",
         "Amplifier_Current:INA240A1D", "Interface_CAN_LIN:TJA1051T-3", "Device:R", "Device:C"]
RAILS = ["GND", "+3V3", "+5V"]


def _rail_for(name: str, rng) -> str:
    n = name.upper()
    if any(k in n for k in ("GND", "VSS", "COM", "RTN")):
        return "GND"
    if any(k in n for k in ("VDD", "VBAT", "VCC", "VIN", "V+", "VIO", "REF")):
        return rng.choice(["+3V3", "+3V3", "+5V"])
    return rng.choice(RAILS)


def _gen_power(rng):
    return {"part": rng.choice(PARTS), "rot": rng.choice([0, 90, 180, 270]), "mirror": rng.choice([None, None, "y"]),
            "frac": rng.choice([0.3, 0.6, 1.0]), "seed": rng.random()}


def _build_power(work, c):
    import random
    rng = random.Random(c["seed"])
    sch = _fresh(work)
    r = SC.add_symbol(sch, c["part"], 127, 101.6, rotation_deg=c["rot"], mirror=c["mirror"])["ref"]
    pins = [p for p in SC.get_symbol_pins(sch, r) if p["type"] != "no_connect"]  # KiCad never connects NC pins
    chosen = [p for p in pins if rng.random() < c["frac"]] or pins[:1]
    want, crowded = {}, set()
    for p in chosen:
        rail = _rail_for(p["name"], rng)
        out = SC.connect_power(sch, p["pin"], rail)
        if "note" in out:
            crowded.add(out["symbol"])
        # KiCad stacks pins of one name (an STM32's VSS 23, 35 and 47): what is drawn on one is on them all
        want.setdefault(rail, set()).update(q["pin"] for q in pins if (q["x_mm"], q["y_mm"]) == (p["x_mm"], p["y_mm"]))
    return sch, r, want, crowded


def test_power_symbols_never_collide_and_pins_get_their_rail(work):
    def holds(c, res):
        sch, r, want, crowded = res
        # boxed in by its neighbours, the tool says so; most of a chip's pins on random rails is as crowded as it gets
        assert len(crowded) <= 1 + 0.3 * sum(map(len, want.values())), crowded
        got = {n["name"].lstrip("/"): set(n["pins"]) for n in get_netlist(sch)["nets"]}
        for rail, pins in want.items():
            assert got.get(rail) == pins, f"rail {rail}: netlist has {sorted(got.get(rail, []))}, asked {sorted(pins)}"
        boxes = {ref: b for ref, b in _power_boxes(sch).items() if ref not in crowded}
        items = sorted(boxes.items())
        for (a, ba), (b, bb) in itertools.combinations(items, 2):
            assert not _hits(ba, bb), f"power symbols {a} and {b} overlap: {ba} {bb}"
        part_shapes = [(ref, b) for ref, b in _shape_boxes(sch) if not ref.startswith("#")]
        part_text = [(ref, b) for ref, f, b in _text_boxes(sch) if not ref.startswith("#")]
        for ref, box in items:
            hit = [o for o, b in part_shapes + part_text if _hits(box, [b])]
            assert not hit, f"power symbol {ref} {box} lies on {hit}"
        for seg in _segments(sch):  # stubs and joins never cross the part
            for ref, b in part_shapes:
                assert not _crosses(seg, b), f"power wire {seg} crosses {ref}"
        return True

    P.postcondition(lambda c: _build_power(work, c), _gen_power, holds, seeds=range(14))


def _segments(sch):
    tree = S.parse(Path(sch).read_text(encoding="utf-8"))
    out = []
    for w in S.find(tree, "wire"):
        pts = [(float(p[1]), float(p[2])) for p in S.find(S.first(w, "pts"), "xy")]
        out += list(zip(pts, pts[1:]))
    return out


def _crosses(seg, box) -> bool:
    (x1, y1), (x2, y2) = seg
    l, t, r, b = box
    e = 0.25  # the 0.2 thickening above plus a little: a wire ending on a pin is fine
    if x1 == x2:
        lo, hi = min(y1, y2) + e, max(y1, y2) - e
        return l + e < x1 < r - e and lo < b and hi > t and lo < hi
    lo, hi = min(x1, x2) + e, max(x1, x2) - e
    return t + e < y1 < b - e and lo < r and hi > l and lo < hi


# ----------------------------------------------------------------------------- 3. power flag
def test_power_flag_beside_an_existing_power_symbol(work):
    def run(c):
        sch = _fresh(work)
        u = SC.add_symbol(sch, "Regulator_Linear:AP2112K-3.3", 127, 101.6, rotation_deg=c["rot"])["ref"]
        for pin, rail in ((f"{u}.1", "+5V"), (f"{u}.3", "+5V"), (f"{u}.2", "GND"), (f"{u}.5", "+3V3")):
            SC.connect_power(sch, pin, rail)
        SC.add_no_connect(sch, f"{u}.4")
        for pin in c["flag"]:
            SC.add_power_flag(sch, f"{u}.{pin}")
        return sch

    def holds(c, sch):
        boxes = sorted(_power_boxes(sch).items())
        for (a, ba), (b, bb) in itertools.combinations(boxes, 2):
            assert not _hits(ba, bb), f"{a} and {b} overlap: {ba} {bb}"
        erc = run_erc(sch)
        undriven = [d for d in erc.get("details", []) if d["type"] == "power_pin_not_driven"]
        assert not undriven, f"flagged rails still undriven: {undriven}"
        return True

    P.postcondition(run, lambda rng: {"rot": rng.choice([0, 90, 180, 270]), "flag": ["1", "2"]}, holds,
                    seeds=range(4))


# ----------------------------------------------------------------------------- 4. reference / value text
FIELD_PARTS = [("Device:R", None), ("Device:C", None), ("Device:LED", None), ("Device:D", None),
               ("Device:L", None), ("Device:C_Polarized", None), ("Device:D_TVS", None),
               ("Transistor_FET:CSD18540Q5B", None), ("Amplifier_Operational:LM358", 1),
               ("Driver_FET:IR2104", None), ("Regulator_Linear:AP2112K-3.3", None),
               ("Device:Crystal_GND24", None), ("Device:FerriteBead_Small", None)]


def test_reference_and_value_clear_of_body_and_each_other(work):
    def run(c):
        sch = _fresh(work)
        refs = []
        for (lib, unit), x in zip(c["parts"], (76.2, 127, 177.8)):
            r = SC.add_symbol(sch, lib, x, 101.6, value=c["value"], rotation_deg=c["rot"], mirror=c["mirror"],
                              **({"unit": unit} if unit else {}))
            refs.append(r["ref"])
        return sch, refs

    def holds(c, res):
        sch, refs = res
        texts = _text_boxes(sch)
        shapes = _shape_boxes(sch)
        for (ra, fa, ba), (rb, fb, bb) in itertools.combinations(texts, 2):
            assert not _overlap(ba, bb), f"{ra} {fa} {ba} overlaps {rb} {fb} {bb}"
        for ref, field, box in texts:
            hit = [o for o, b in shapes if _overlap(box, b)]
            assert not hit, f"{ref} {field} {box} lies on the body of {hit} (rot {c['rot']}, mirror {c['mirror']})"
            body = [b for o, b in shapes if o == ref]
            l, t = min(b[0] for b in body), min(b[1] for b in body)
            r_, b_ = max(b[2] for b in body), max(b[3] for b in body)
            gap = max(l - box[2], box[0] - r_, t - box[3], box[1] - b_)
            assert gap < 7.62, f"{ref} {field} drifted {gap:.1f} mm from its body"
        return True

    def gen(rng):
        return {"parts": rng.sample(FIELD_PARTS, 3), "rot": rng.choice([0, 90, 180, 270]),
                "mirror": rng.choice([None, "x", "y"]), "value": rng.choice([None, "10k", "100n 100V", "CSD18540Q5B"])}

    P.postcondition(run, gen, holds, seeds=range(24))


def test_fields_keep_their_text_and_netlist(work):
    """Placing the fields neatly changes nothing electrical: same netlist, same values."""
    def run(c):
        sch = _fresh(work)
        a = SC.add_symbol(sch, "Device:R", 101.6, 101.6, value="4k7", rotation_deg=c["rot"])["ref"]
        b = SC.add_symbol(sch, "Device:C", 152.4, 101.6, value="1u", rotation_deg=c["rot"])["ref"]
        R.route_schematic(sch, {"N": [f"{a}.2", f"{b}.1"]})
        return sch, a, b

    def holds(c, res):
        sch, a, b = res
        comps = {x["ref"]: x["value"] for x in get_netlist(sch)["components"]}
        assert comps == {a: "4k7", b: "1u"}, comps
        assert {frozenset(n["pins"]) for n in get_netlist(sch)["nets"] if len(n["pins"]) > 1} == \
            {frozenset((f"{a}.2", f"{b}.1"))}
        return True

    P.postcondition(run, lambda rng: {"rot": rng.choice([0, 90, 180, 270])}, holds, seeds=range(4))
