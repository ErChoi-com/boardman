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
        out = SC.move_schematic_symbol(sch, "X1", x, y, relative=c["relative"], **kw)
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
