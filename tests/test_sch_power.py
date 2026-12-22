"""wire_power puts exactly the pins it is given on the rail, in kicad-cli's netlist, and draws one power symbol
for each group of pins near each other, counted in the file.

Why: a pin left off a rail, or a wire that touches another net on its way, is a dead or shorted board, and the
picture looks right either way.
"""
from __future__ import annotations

import itertools
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import sch_power as PW
from kicad_mcp import schematic as SC
from kicad_mcp import sexpr as S
from kicad_mcp.project import create_project
from kicad_mcp.sync import get_netlist
from test_sch_router import _build, _gen_layout

_n = itertools.count()


def _fresh(work):
    return create_project(str(work / f"w{next(_n)}"), "t")["schematic"]


def _nets(sch) -> dict:
    return {n["name"].lstrip("/"): set(n["pins"]) for n in get_netlist(sch)["nets"] if not n["name"].startswith("unconnected-")}


def _symbols(sch, rail) -> int:
    """Power symbols on the page that name this rail (a power symbol's net is its Value)."""
    out = 0
    for s in S.find(S.parse(Path(sch).read_text(encoding="utf-8")), "symbol"):
        prop = {p[1]: p[2] for p in S.find(s, "property")}
        out += prop["Reference"].startswith("#PWR") and prop["Value"] == rail
    return out


def test_exactly_the_given_pins_are_on_the_rail(work):
    """Random parts, their pins dealt to +3V3, GND, a signal net wired first, and nothing. Catches: a pin
    missed, the rail's wires joining the signal net or a pin nobody named, more symbols than were reported."""
    from kicad_mcp.sch_router import route_schematic

    def run(c):
        sch, nets = _build(work, c)
        groups = list(nets.values())
        signal, rest = groups[0], [p for g in groups[1:] for p in g]
        route_schematic(sch, {"SIG": signal})
        want = {"+3V3": rest[::2], "GND": rest[1::2]}
        outs = {rail: PW.wire_power(sch, rail, pins) for rail, pins in want.items() if pins}
        return sch, set(signal), {r: p for r, p in want.items() if p}, outs

    def holds(c, res):
        sch, signal, want, outs = res
        got = _nets(sch)
        assert {r: set(p) for r, p in want.items()} == {r: got.pop(r, set()) for r in want}, (want, _nets(sch))
        assert list(got.values()) == [signal], f"other nets: {got}, wanted only {signal}"
        for rail, out in outs.items():
            assert out["rail"] == rail and sorted(p for g in out["groups"] for p in g) == sorted(want[rail]), out
            assert _symbols(sch, rail) == len(out["symbols"]) >= len(out["groups"]), (rail, out)

    P.postcondition(run, lambda rng: P.SKIP if len((c := _gen_layout(rng))["parts"]) < 4 else c, holds, seeds=range(14), min_cases=6)


def test_pins_near_each_other_share_one_symbol(work):
    """Three resistors side by side and one across the page. Catches: a symbol per pin (what the tool is there
    to avoid), reach_mm ignored, a second run stacking more symbols on pins already on the rail."""
    def fresh():
        sch = _fresh(work)
        for i, x in enumerate((50.8, 60.96, 71.12, 177.8)):
            SC.add_symbol(sch, "Device:R", x, 76.2, ref=f"R{i + 1}")
        return sch

    top = [f"R{i}.1" for i in (1, 2, 3, 4)]
    for reach, groups in ((15.24, [["R1.1", "R2.1", "R3.1"], ["R4.1"]]), (5.08, [[p] for p in top])):
        sch = fresh()
        out = PW.wire_power(sch, "+5V", top, reach_mm=reach)
        assert sorted(out["groups"]) == groups and _symbols(sch, "+5V") == len(groups), (reach, out)
        assert _nets(sch) == {"+5V": set(top)}, _nets(sch)
        text = Path(sch).read_text(encoding="utf-8")
        assert PW.wire_power(sch, "+5V", top, reach_mm=reach)["symbols"] == []
        assert Path(sch).read_text(encoding="utf-8") == text, "a second run changed the file"


def test_bad_pins_change_nothing(work):
    """Catches: the pins before the bad one wired and saved before it is noticed."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 50.8, 76.2, ref="R1")
    text = Path(sch).read_text(encoding="utf-8")
    for rail, pins in (("GND", ["R1.1", "R9.1"]), ("GND", ["R1.1", "R1.7"]), ("GND", ["R1.1", "R1.1"]), ("GND", []),
                       ("GND", "R1.1"), ("GND", ["R1"]), ("NO_SUCH_RAIL", ["R1.1"])):
        try:
            PW.wire_power(sch, rail, pins)
        except (ValueError, KeyError, FileNotFoundError):
            assert Path(sch).read_text(encoding="utf-8") == text, (rail, pins)
        else:
            raise AssertionError(f"wire_power({rail!r}, {pins!r}) accepted")
