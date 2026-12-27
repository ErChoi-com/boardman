"""lint_schematic finds every orphan wire end and floating label planted in a wired schematic, at
the planted spot, and reports none on the schematic as wired.

Why: an orphan wire (one end on nothing) or a label beside a wire instead of on it looks
connected on screen but isn't; a lint that misses one (or cries wolf on every pin stub, so
callers stop reading it) lets an open circuit through to the board.
"""
from __future__ import annotations

from pathlib import Path

from quality import properties as P

ORPHAN = ("dangling_wire_end", "floating_label", "zero_length_wire")


def _wired(sch):
    """Three resistors in a chain, both ends on the same pair of labels (no single-use labels)."""
    from kicad_mcp.sch import schematic as SC
    parts = [SC.add_symbol(sch, "Device:R", 76.2 + 25.4 * i, 76.2, rotation_deg=90) for i in range(3)]
    for a, b in zip(parts, parts[1:]):
        SC.connect_pins(sch, f"{a['ref']}.2", f"{b['ref']}.1")
    SC.label_pin(sch, f"{parts[0]['ref']}.1", "IN")
    SC.label_pin(sch, f"{parts[-1]['ref']}.2", "IN")
    return parts


def _orphans(sch):
    from kicad_mcp.sch.schematic_extra import lint_schematic
    return [i for i in lint_schematic(sch)["issues"] if i["kind"] in ORPHAN]


def _gen_plant(rng):
    """One planted fault, in open space below the parts (on grid, so only the fault itself is wrong)."""
    x, y = 50.8 + 2.54 * rng.randint(0, 40), 101.6 + 2.54 * rng.randint(0, 20)
    kind = rng.choice(["free_wire", "pin_stub", "label_off_wire", "label_alone", "zero_wire"])
    return {"kind": kind, "x": round(x, 2), "y": round(y, 2), "len": 2.54 * rng.randint(1, 6)}


def test_lint_finds_planted_orphans_and_nothing_else(project):
    from kicad_mcp.sch import schematic as SC
    sch = project["schematic"]
    parts = _wired(sch)
    assert not _orphans(sch), f"lint reports orphans on a wired schematic: {_orphans(sch)}"
    base = Path(sch).read_text(encoding="utf-8")

    def plant(case):
        Path(sch).write_text(base, encoding="utf-8")
        x, y, L = case["x"], case["y"], case["len"]
        if case["kind"] == "free_wire":
            SC.add_wire(sch, [[x, y], [x + L, y]])
            return {("dangling_wire_end", (x, y)), ("dangling_wire_end", (round(x + L, 2), y))}
        if case["kind"] == "pin_stub":  # one end on a pin, the other on nothing
            p = next(q for q in SC.get_symbol_pins(sch, parts[1]["ref"]) if q["pin"].endswith(".1"))
            px, py = p["x_mm"], p["y_mm"]
            SC.add_wire(sch, [[px, py], [px, py + L]])
            return {("dangling_wire_end", (round(px, 2), round(py + L, 2)))}
        if case["kind"] == "label_off_wire":  # a wire, and its label one grid step beside it
            SC.add_wire(sch, [[x, y], [x + L, y]])
            SC.add_label(sch, "IN", x, y + 1.27)
            return {("dangling_wire_end", (x, y)), ("dangling_wire_end", (round(x + L, 2), y)),
                    ("floating_label", (x, round(y + 1.27, 2)))}
        if case["kind"] == "label_alone":
            SC.add_label(sch, "IN", x, y)
            return {("floating_label", (x, y))}
        text = Path(sch).read_text(encoding="utf-8")  # zero-length wire (add_wire skips those)
        i = text.rfind("\n\t(sheet_instances")
        Path(sch).write_text(text[:i + 1] + "\t" + SC._wire([(x, y), (x, y)]) + "\n" + text[i + 1:], encoding="utf-8")
        return {("zero_length_wire", (x, y))}

    def holds(case, want):
        got = {(i["kind"], (round(i["at"][0], 2), round(i["at"][1], 2))) for i in _orphans(sch)}
        missing = want - got
        assert not missing, f"{case['kind']}: lint missed {sorted(missing)}; got {sorted(got)}"
        extra = {g for g in got if g[0] != "dangling_wire_end" or case["kind"] != "zero_wire"} - want
        assert not extra, f"{case['kind']}: lint reports {sorted(extra)} that wasn't planted"

    P.postcondition(plant, _gen_plant, holds, seeds=range(25))


def test_units_of_one_part_are_not_duplicate_references(work):
    """Catches: every placed unit of a multi-unit part (an LM393's two comparators and its power
    unit, all 'U1') reported as a duplicate reference, so check_board failed a clean schematic on
    the discrete buck converter. A real duplicate (two resistors both 'R1', or a resistor given the
    comparator's reference) is still an error."""
    from kicad_mcp.sch import sch_units_buses as M
    from kicad_mcp.sch import schematic as SC
    from kicad_mcp.design.project import create_project
    from kicad_mcp.sch.schematic_extra import lint_schematic

    def dups(sch):
        return sorted(i["ref"] for i in lint_schematic(sch)["issues"] if i["kind"] == "duplicate_reference")
    sch = create_project(str(work / "units"), "u")["schematic"]
    M.add_symbol_units(sch, "Comparator:LM393", 50.8, 50.8, ref="U1", units=[1, 2, 3])
    a = SC.add_symbol(sch, "Device:R", 50.8, 101.6)["ref"]
    b = SC.add_symbol(sch, "Device:R", 76.2, 101.6)["ref"]
    assert dups(sch) == [], lint_schematic(sch)["issues"]
    SC.set_symbol_field(sch, b, "Reference", a)
    assert dups(sch) == [a], "two resistors sharing a reference must be reported"
    SC.set_symbol_field(sch, a, "Reference", "U1")
    assert "U1" in dups(sch), "a resistor given the comparator's reference must be reported"
