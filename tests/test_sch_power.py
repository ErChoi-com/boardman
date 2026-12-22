"""wire_power puts exactly the pins it is given on the rail, in kicad-cli's netlist, and draws one power symbol
for each group of pins near each other, counted in the file. The symbol is above a supply's pins or below
ground's, and a capacitor on its own is wired to the nearest load.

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


def _parts(work, *parts) -> str:
    """A schematic of resistors (R..) and capacitors (C..): (ref, x, y of its pin 1 in 1.27 mm steps, rotation)."""
    sch = _fresh(work)
    for ref, x, y, rot in parts:
        lib = "Device:C" if ref[0] == "C" else "Device:R"
        dx, dy = {0: (0, 3), 180: (0, -3), 90: (3, 0), 270: (-3, 0)}[rot]     # both have pin 1 3.81 mm off centre
        SC.add_symbol(sch, lib, (x + dx) * 1.27, (y + dy) * 1.27, ref=ref, rotation_deg=rot)
        at = SC._pin_xy(SC.Sch(sch), f"{ref}.1")
        assert (round(at["x_mm"] / 1.27), round(at["y_mm"] / 1.27)) == (x, y), (ref, at)
    return sch


def _symbol_places(sch, rail) -> list:
    """(x, y) in 1.27 mm steps of each power symbol of this rail, from the file."""
    out = []
    for s in S.find(S.parse(Path(sch).read_text(encoding="utf-8")), "symbol"):
        prop = {p[1]: p[2] for p in S.find(s, "property")}
        if prop["Reference"].startswith("#PWR") and prop["Value"] == rail:
            out.append(tuple(float(v) / 1.27 for v in S.first(s, "at")[1:3]))
    return out


def test_pins_share_a_symbol_up_to_the_reach(work):
    """Two pins 12 steps (15.24 mm, the default) apart are one group and 13 are two; a reach under one step still
    means one step. Catches: a longer default, the reach not turned into grid steps, a floor of two steps."""
    for apart, groups in ((12, 1), (13, 2)):
        for dx, dy in ((apart, 0), (apart - 5, 5)):
            out = PW.wire_power(_parts(work, ("R1", 40, 60, 0), ("R2", 40 + dx, 60 + dy, 0)), "+5V", ["R1.1", "R2.1"])
            assert len(out["groups"]) == groups, (dx, dy, out)
    sch = _fresh(work)
    SC.add_symbol(sch, "Connector_Generic:Conn_01x02", 101.6, 76.2, ref="J1")       # its pins are two steps apart
    out = PW.wire_power(sch, "+5V", ["J1.1", "J1.2"], reach_mm=0.5)
    assert sorted(out["groups"]) == [["J1.1"], ["J1.2"]], out


def test_a_lone_capacitor_goes_to_the_nearest_load(work):
    """Capacitor C1 is out of reach of every load; it is wired to the one whose nearest pin is closest, across and
    down added up. Catches: the farthest load taken, a load measured by its farthest pin, only the distance across
    counted or the two subtracted, the capacitor grouped but not wired (it would get a symbol of its own)."""
    cases = (  # C1 is at (70, 60)
        (("R1", 40, 60), ("R2", 88, 60), ["C1.1", "R2.1"]),                       # 30 and 18 away
        (("R1", 53, 60), ("R2", 95, 60), ["C1.1", "R1.1"]),                       # 17 and 25
        (("R1", 60, 72), ("R2", 88, 60), ["C1.1", "R2.1"]),                       # 10 + 12 and 18
        (("R1", 60, 48), ("R2", 88, 60), ["C1.1", "R2.1"]),                       # the same, from above
        (("R1", 41, 60), ("R3", 52, 60), ("R2", 90, 60), ["C1.1", "R1.1", "R3.1"]),   # 29 and 18, and 20
    )
    for *loads, want in cases:
        sch = _parts(work, *((ref, x, y, 0) for ref, x, y in loads), ("C1", 70, 60, 0))
        pins = [f"{ref}.1" for ref, *_ in loads]
        for order in (pins + ["C1.1"], ["C1.1"] + pins[::-1]):
            copy = Path(sch).with_name(f"o{next(_n)}.kicad_sch")
            copy.write_text(Path(sch).read_text(encoding="utf-8"), encoding="utf-8")
            out = PW.wire_power(str(copy), "+5V", order)
            assert sorted(out["groups"]) == sorted([want, [p for p in pins if p not in want]]), (order, out)
            assert _symbols(copy, "+5V") == 2, (order, out)


def test_the_symbol_is_at_the_rails_end_of_the_group(work):
    """Three pins at different heights: a supply's symbol is above the top one, ground's below the bottom one.
    Catches: any other pin chosen, so power runs up the page."""
    for ys in itertools.permutations((50, 53, 56)):
        for rail, rot in (("+5V", 0), ("GND", 180)):       # pin 1 points the symbol's way
            sch = _parts(work, *((f"R{i + 1}", 60 + 6 * i, y, rot) for i, y in enumerate(ys)))
            out = PW.wire_power(sch, rail, ["R1.1", "R2.1", "R3.1"])
            (_, y), = _symbol_places(sch, rail)
            assert y < min(ys) if rail == "+5V" else y > max(ys), (rail, ys, y, out)


def test_level_pins_give_the_symbol_to_the_one_facing_it(work):
    """Two pins level with each other, one pointing the symbol's way (up for a supply, down for ground) and one
    sideways, in either order. Catches: the first one taken, whose symbol then hangs on a bent stub."""
    for rail, rot in (("+5V", 0), ("GND", 180)):
        for order in (("R1.1", "R2.1"), ("R2.1", "R1.1")):
            sch = _parts(work, ("R1", 60, 60, 270), ("R2", 70, 60, rot))
            PW.wire_power(sch, rail, list(order))
            (x, y), = _symbol_places(sch, rail)
            assert x == 70 and (y < 60) == (rail == "+5V") and y != 60, (rail, order, x, y)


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
