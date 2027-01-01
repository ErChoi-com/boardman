"""move_schematic_symbol and add_symbol: a part goes where it was told, its connections go with it, and no unit of it is
on the sheet twice.

Fails if a relative move takes one of its two numbers as a place on the sheet; if a turned part drags its label stubs
along as they were, so that they run back over the part; if a move changes a net; if unit A of an op-amp can be placed
a second time beside the first (two units with the same pins, of which only one reaches the board).
"""
from __future__ import annotations

import itertools

from quality import properties as P

from kicad_mcp.design.project import create_project
from kicad_mcp.design.sync import get_netlist
from kicad_mcp.sch import sch_move as MV
from kicad_mcp.sch import schematic as SC

_n = itertools.count()


def _labels(sch) -> list:
    return [(lb["x_mm"], lb["y_mm"]) for lb in SC.list_schematic_items(sch)["labels"]]


def _pins(sch, ref) -> dict:
    return {p["pin"]: (p["x_mm"], p["y_mm"]) for p in SC.get_symbol_pins(sch, ref)}


def _nets(sch) -> set:
    return {frozenset(n["pins"]) for n in get_netlist(sch)["nets"]}


def test_a_wired_part_is_moved_and_turned_as_told(work):
    def gen(rng):
        return {"at": [rng.randrange(80, 120) * 1.27, rng.randrange(60, 90) * 1.27], "rot": rng.choice([0, 90, 180, 270]),
                "to": rng.choice([None, 0, 90, 180, 270]), "relative": rng.random() < 0.5,
                "by": [rng.choice([-1, 1]) * rng.randrange(8, 25) * 1.27 for _ in "xy"],
                "lib": rng.choice(["Device:R", "Device:C", "Device:D"])}

    def build(c):
        sch = create_project(str(work / f"m{next(_n)}"), "t")["schematic"]
        SC.add_symbol(sch, c["lib"], *c["at"], ref="X1", rotation_deg=c["rot"])
        for i, net in enumerate(("A", "B", "A", "B")):      # each net has a second part, far off
            if i >= 2:
                SC.add_symbol(sch, "Device:R", 25.4 * i, 177.8, ref=f"R{i}")
            SC.label_pin(sch, f"R{i}.1" if i >= 2 else f"X1.{i + 1}", net)
        return sch

    def move(c):
        sch = build(c)
        before = {"nets": _nets(sch), "pins": _pins(sch, "X1"), "labels": _labels(sch)}
        x, y = c["by"] if c["relative"] else [a + b for a, b in zip(c["at"], c["by"])]
        kw = {} if c["to"] is None else {"rotation_deg": c["to"]}
        out = MV.move_schematic_symbol(sch, "X1", x, y, relative=c["relative"], **kw)
        return before, out, {"nets": _nets(sch), "labels": _labels(sch)}

    near = lambda a, b: abs(a[0] - b[0]) < 1e-3 and abs(a[1] - b[1]) < 1e-3  # noqa: E731

    def holds(c, r):
        before, out, after = r
        want = [a + b for a, b in zip(c["at"], c["by"])]
        assert near((out["x_mm"], out["y_mm"]), want), (out, want)
        assert out["rotation_deg"] == (c["rot"] if c["to"] is None else c["to"]), out
        assert after["nets"] == before["nets"], (before["nets"], after["nets"])
        turned = c["to"] not in (None, c["rot"])
        # a stub goes along with a part that only moves; of a turned one the label stays and the wire is drawn anew
        shift = (0, 0) if turned else c["by"]
        for lb in before["labels"]:
            own = any(abs(lb[0] - p[0]) + abs(lb[1] - p[1]) < 10 for p in before["pins"].values())
            there = (lb[0] + shift[0], lb[1] + shift[1]) if own else lb
            assert any(near(there, now) for now in after["labels"]), (lb, there, after["labels"])
        return True

    P.postcondition(move, gen, holds, seeds=range(16))


def test_a_unit_is_placed_once(work):
    """The free units of a part may follow; one that is there is refused and the sheet stays as it was."""
    def run(c):
        sch = create_project(str(work / f"u{next(_n)}"), "t")["schematic"]
        got = []
        for i, unit in enumerate(c["units"]):
            before = SC.Sch(sch).text
            try:
                SC.add_symbol(sch, c["lib"], 50.8 + 25.4 * i, 76.2, ref="U1", unit=unit)
                got.append(True)
            except ValueError:
                got.append(False)
                assert SC.Sch(sch).text == before
        return got

    P.matches_reference(run, lambda c: [u not in c["units"][:i] for i, u in enumerate(c["units"])],
                        lambda rng: {"lib": rng.choice(["Amplifier_Operational:LM358", "Comparator:LM393"]),
                                     "units": [rng.randint(1, 3) for _ in range(4)]}, seeds=range(8))


def _sheet(work, parts, wires=(), powers=()):
    sch = create_project(str(work / f"t{next(_n)}"), "t")["schematic"]
    for ref, lib, x, y in parts:
        SC.add_symbol(sch, lib, x, y, ref=ref)
    for w in wires:
        SC.add_wire(sch, w)
    for pin, net in powers:
        SC.connect_power(sch, pin, net)
    return sch


def test_what_touches_a_moved_parts_pins_stays_connected(work):
    """Two parts drawn pin on pin, as in many makers' sheets, have no wire between them: a move of one cut the connection and said
    nothing (18 of 110 moves on foreign sheets changed a net). A wire from one of its own pins to another goes along."""
    def gen(rng):
        return {"by": [rng.choice([-3, -2, 2, 3, 6]) * 2.54 for _ in "xy"], "turn": rng.choice([None, 90]), "who": rng.choice(["R1", "R2"])}

    def run(c):
        # R1.2 on R2.1 (both at y 83.82); R1.1 has a wire to R3; R2.2 a ground symbol straight on it
        sch = _sheet(work, [("R1", "Device:R", 101.6, 80.01), ("R2", "Device:R", 101.6, 87.63), ("R3", "Device:R", 50.8, 50.8), ("R4", "Device:R", 50.8, 120.65)],
                     [[[101.6, 76.2], [101.6, 46.99], [50.8, 46.99]]])
        SC.add_symbol(sch, "power:GND", 101.6, 91.44)
        SC.add_symbol(sch, "power:GND", 50.8, 124.46)
        before = _nets(sch)
        out = MV.move_schematic_symbol(sch, c["who"], *c["by"], relative=True, **({} if c["turn"] is None else {"rotation_deg": c["turn"]}))
        return before, _nets(sch), out

    def holds(c, r):
        assert frozenset(["R1.2", "R2.1"]) in r[0] and frozenset(["R2.2", "R4.2"]) in r[0], r[0]
        assert r[1] == r[0], (c, r)
        assert "now_connected" not in r[2]

    P.postcondition(run, gen, holds, seeds=range(8))


def test_a_wire_that_others_join_stays_to_the_joint(work):
    """One long wire from a chip's pin with parts hung on it by dots: drawn anew from its far end it left them behind, and the move was refused."""
    sch = _sheet(work, [("R1", "Device:R", 101.6, 101.6), ("R2", "Device:R", 127, 80.01), ("R3", "Device:R", 152.4, 73.66)],
                 [[[101.6, 97.79], [101.6, 50.8]], [[101.6, 76.2], [127, 76.2]], [[101.6, 69.85], [152.4, 69.85]]])
    for y in (76.2, 69.85):
        SC.add_junction(sch, 101.6, y)
    before = _nets(sch)
    assert frozenset(["R1.1", "R2.1", "R3.1"]) in before, before
    for by in ((7.62, 5.08), (-12.7, 2.54)):
        MV.move_schematic_symbol(sch, "R1", *by, relative=True)
        assert _nets(sch) == before


def test_a_move_that_would_join_two_nets_is_refused(work):
    """Put down on another net's wire ends, a part connected what it landed on. The sheet stays, and the answer names the pins."""
    import pytest
    sch = _sheet(work, [("R1", "Device:R", 101.6, 80.01), ("R2", "Device:R", 127, 80.01), ("R3", "Device:R", 152.4, 80.01)],
                 [[[101.6, 76.2], [127, 76.2]]])
    SC.label_pin(sch, "R3.1", "OTHER")
    SC.label_pin(sch, "R1.2", "OTHER")
    was = SC.Sch(sch).text
    with pytest.raises(ValueError, match=r"would join R\d\.\d to R\d\.\d.*nothing was written"):
        MV.move_schematic_symbol(sch, "R2", 152.4, 80.01)
    assert SC.Sch(sch).text == was
    # a part with nothing on it may be put on a wire's end: the answer says what it touches now
    sch = _sheet(work, [("R1", "Device:R", 101.6, 80.01), ("R2", "Device:R", 127, 80.01)], [[[101.6, 76.2], [152.4, 76.2]]])
    out = MV.move_schematic_symbol(sch, "R2", 152.4, 80.01)
    assert out["now_connected"] == {"R2.1": ["R1.1"]}, out


def test_a_part_between_the_grid_lines_is_read_as_it_is(work):
    """Sheets drawn on half steps (0.635 mm) have pins at 169.545: rounded to 0.01 mm the pin came out as .54 and the ground symbol on
    it as .55, so the package's own reading saw no connection there, and moves, tidying and redrawing went wrong or were refused."""
    from kicad_mcp.sch.nets_kept import joins
    shift = 0.635
    for dx in (0, shift):
        for dy in (0, shift, 3 * shift):
            sch = _sheet(work, [("R1", "Device:R", 101.6, 80.01), ("R2", "Device:R", 101.6, 87.63), ("R3", "Device:R", 127, 87.63)])
            for x in (101.6, 127):
                SC.add_symbol(sch, "power:GND", x, 91.44)
            s = SC.Sch(sch)
            for a, e in sorted(SC.S.top_level_blocks(s.text, "symbol"), reverse=True):
                s.text = s.text[:a] + SC._shift_block(s.text[a:e], dx, dy) + s.text[e:]
            s.save()
            want = {g for g in _nets(sch) if len(g) > 1}
            assert want == {frozenset(["R1.2", "R2.1"]), frozenset(["R2.2", "R3.2"])}, want
            assert {pins for pins, _ in joins(SC.Sch(sch)) if len(pins) > 1} == want, (dx, dy, joins(SC.Sch(sch)))
            MV.move_schematic_symbol(sch, "R2", 7.62, 5.08, relative=True)
            assert {g for g in _nets(sch) if len(g) > 1} == want
