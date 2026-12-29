"""design_from_netlist draws what the drawing check accepts, on crowded chips too: what the FPGA computer (184 parts, a
121-ball FPGA) showed, each fault on the smallest sheet that has it."""
from __future__ import annotations

from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp.design import netlist_design as ND
from kicad_mcp.sch import sch_autoplace as A
from kicad_mcp.sch import sch_drawing_check as D
from kicad_mcp.sch import sch_power as SP
from kicad_mcp.sch import sch_router as R
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project
from kicad_mcp.design.sync import get_netlist

CON = "Connector_Generic:Conn_01x{0:02d} X Connector_PinHeader_2.54mm:PinHeader_1x{0:02d}_P2.54mm_Vertical"
FLASH = "Memory_Flash:W25Q128JVS W25Q128 -"
_n = iter(range(1000))


def _fresh(work):
    return create_project(str(work / f"d{next(_n)}"), "t")["schematic"]


def _issues(sch, *kinds):
    return [i["what"] for i in D.check_drawing(str(sch))["issues"] if not kinds or i["kind"] in kinds]


def _design(work, text):
    r = ND.design_from_netlist(str(Path(work) / f"n{next(_n)}"), "t", text, pcb=False)
    assert r["erc"]["e"] == 0, r
    want, _ = ND.check(ND.parse(text))
    got = {frozenset(n["pins"]) for n in get_netlist(r["sch"])["nets"] if len(n["pins"]) > 1}
    want = {frozenset(m for p in ps for m in want["stacked"].get(p, [p])) for ps in want["nets"].values()}
    assert got == want, [sorted(a ^ b) for a in got - want for b in want - got if a & b]
    return r["sch"]


def test_a_local_label_between_two_port_labels_stands_clear_of_them(work):
    """Mistake caught: a local label's text stands above its line and reached 0.03 mm into the port label of the pin above;
    the router compared grid cells, which are too coarse to see it, and drew one on the other on every such row."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Connector_Generic:Conn_01x05", 101.6, 101.6, ref="J1")
    SC.add_symbol(sch, "Device:R", 200.66, 101.6, ref="R1")
    for n in (1, 2, 4, 5):
        SC.label_pin(sch, f"J1.{n}", f"PORT_{n}", kind="global")
    out = R.route_schematic(sch, {"SIG": ["J1.3", "R1.1"]}, max_length=50.8)
    assert out["labelled"] == 1, out
    assert not _issues(sch, "text_overlap")


def test_the_name_of_a_wired_net_goes_where_its_text_is_clear(work):
    """Mistake caught: a net's name put on the middle of its short wire over the part beside it, or across another wire,
    counted by grid cells and only along the wire, though its text had room across it."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 101.6, 101.6, ref="R1", rotation_deg=90)
    SC.add_symbol(sch, "Device:R", 114.3, 101.6, ref="R2", rotation_deg=90)
    SC.connect_pins(sch, "R1.2", "R2.1")
    ND._name_nets(sch, {"A_LONG_NET_NAME": ["R1.2", "R2.1"]})
    labels = D._wires_and_labels(SC.Sch(sch).tree)[1]
    assert [lb[1] for lb in labels] == ["A_LONG_NET_NAME"]
    assert not _issues(sch, "text_overlap")


def _ports_by_pin(sch, ref, names):
    """Each pin of `ref` -> the port labels straight out from it, by name: [(name, how far off the pin's row, mm)]."""
    s, labels = SC.Sch(sch), D._wires_and_labels(SC.Sch(sch).tree)[1]
    out = {}
    for n in range(1, len(names) + 1):
        y = SC._pin_xy(s, f"{ref}.{n}")["y_mm"]
        x = SC._pin_xy(s, f"{ref}.{n}")["x_mm"]
        out[n] = sorted((abs(xy[0] - x), text, round(xy[1] - y, 2)) for _, text, xy, _ in labels if abs(xy[1] - y) < 1.27)
    return {n: near[0][1:] for n, near in out.items() if near}


def test_a_port_with_a_pull_up_leaves_its_neighbours_their_rows(work):
    """Mistake caught: the port label of a net with a pull-up went back before those of the pins beside it and stood in
    their rows, so that they stepped aside or were drawn over it."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Connector_Generic:Conn_01x05", 101.6, 101.6, ref="J1")
    SC.add_symbol(sch, "Device:R", 71.12, 101.6, ref="R1", rotation_deg=90)
    SC.label_pin(sch, "R1.1", "PULLED_UP", kind="global")
    for n in (1, 2, 3, 4):
        SC.label_pin(sch, f"J1.{n}", f"NEIGHBOUR{n}", kind="global")
    A.auto_layout_schematic(sch, {"PULLED_UP": ["R1.1", "J1.5"]}, power={"+3V3": ["R1.2"]})
    at = _ports_by_pin(sch, "J1", range(5))
    assert {n: at.get(n) for n in (1, 2, 3, 4)} == {n: (f"NEIGHBOUR{n}", 0) for n in (1, 2, 3, 4)}, at
    assert "PULLED_UP" in [lb[1] for lb in D._wires_and_labels(SC.Sch(sch).tree)[1]]
    assert not _issues(sch, "text_overlap", "wire_through_part")


def test_room_is_kept_at_both_chips_a_port_net_is_on(work):
    """Mistake caught: 5 mm kept free before the pins of a second chip on a net to another sheet, whose labels are as long
    as the first one's: a part was put there and the labels were drawn over each other."""
    names = [f"A_LONG_NAME{i}" for i in range(1, 5)]
    net = f"@a\nJ1 {CON.format(4)}\nJ2 {CON.format(4)}\n@b\nJ3 {CON.format(4)}\n" + "\n".join(
        f"{n}: J1.{i} J2.{i} J3.{i}" for i, n in enumerate(names, 1))
    root = Path(_design(work, net))
    sheet = next(f for f in root.parent.glob("*.kicad_sch") if '"J2"' in f.read_text(encoding="utf-8"))
    for ref in ("J1", "J2"):
        at = _ports_by_pin(sheet, ref, names)
        assert at == {i: (n, 0) for i, n in enumerate(names, 1)}, (ref, at)
    assert not _issues(sheet), _issues(sheet)


def test_a_ground_stub_keeps_off_the_rows_of_the_pins_below(work):
    """Mistake caught: the ground of a connector's top pin drawn down across the way out of the pins under it, so that their
    labels had no room and were crossed by it."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Connector_Generic:Conn_01x04", 101.6, 101.6, ref="J1")
    cells, _, _ = SP.power_spot(sch, "J1.1", "power:GND")
    m = R._Model(SC.Sch(sch), by_name=False)
    end = cells[-1]
    for n in (2, 3, 4):
        (x, y), (ox, _) = m.pins[f"J1.{n}"]["cell"], m.pins[f"J1.{n}"]["out"]
        assert not (end[1] >= y and 0 < (end[0] - x) * ox <= 8), (n, cells)


def test_one_pin_out_of_reach_leaves_the_others_of_its_rail_wired(work):
    """Mistake caught: with fallback='none' (how rails are wired) the first pin no wire could reach ended its net, and every
    capacitor still to come was left joined to the chip by name only."""
    sch = _fresh(work)
    for i, ref in enumerate(("R1", "R2", "R3", "R4")):
        SC.add_symbol(sch, "Device:R", 50.8 + 12.7 * i, 101.6, ref=ref)
    s = SC.Sch(sch)
    l, t, r, b = 71.12, 91.44, 81.28, 111.76      # another net's wire all round R3
    for a, c in (((l, t), (r, t)), ((r, t), (r, b)), ((r, b), (l, b)), ((l, b), (l, t))):
        s.insert(SC._wire([a, c]))
    s.save()
    out = R.route_schematic(sch, {"N": ["R1.1", "R2.1", "R3.1", "R4.1"]}, fallback="none", physical=True, crossings=False, hop=0,
                            max_detour=10)
    assert out["unrouted"] == ["R3.1"] and out["wired"] == 2, out


def test_a_bank_with_a_pull_up_beside_it_is_still_wired_to_the_chip(work):
    """Mistakes caught: a pull-up on the rail counted as the load of the capacitors by it, which then got a supply symbol
    of their own and no wire to the chip; and a rail's capacitor, unlike a signal's, was never wired across another wire."""
    for wall in (False, True):
        sch = _fresh(work)
        SC.add_symbol(sch, "Connector_Generic:Conn_01x04", 88.9, 101.6, ref="J1", mirror="y")
        for i, (lib, ref) in enumerate((("Device:C", "C1"), ("Device:C", "C2"), ("Device:R", "R1"))):
            SC.add_symbol(sch, lib, 114.3 + 7.62 * i, 101.6, ref=ref)
        if wall:
            s = SC.Sch(sch)
            s.insert(SC._wire([(104.14, 45.72), (104.14, 157.48)]))
            s.save()
        SP._wire_power(sch, "+3V3", ["J1.1", "C1.1", "C2.1", "R1.1"], crossings=False)
        s = SC.Sch(sch)
        _, _, phys, _ = D._connectivity(s, *D._wires_and_labels(s.tree))
        assert len({phys.find(("P", p)) for p in ("J1.1", "C1.1", "C2.1")}) == 1, wall


def test_a_capacitor_to_a_ground_without_a_symbol_stands_upright(work):
    """Mistake caught: capacitors between a chip's own supply and its own ground (VCCPLL0, GNDPLL0: labels, no power symbol)
    drawn in line with the pin, on their side."""
    net = f"""U1 {FLASH}
C1 C 100n 0402 NEAR=U1.5
C2 C 4.7u 0402
R1-R4 R 100 0402
VCCPLL0: U1.5 C1.1 C2.1 R1.1
GNDPLL0: U1.3 C1.2 C2.2 R2.1
+3V3: U1.8 R1.2 R3.1 R4.1
GND: U1.4 R2.2
SS: U1.1 R3.2
CLK: U1.6 R4.2
NC: U1.2 U1.7
"""
    assert not _issues(_design(work, net), "power_upside_down", "floating_cap")


def test_a_chip_with_many_capacitors_has_them_all_near_and_wired(work):
    """Mistake caught: whoever came last found the room by the supply pin taken and stood past decap_max, or was left on its
    own; nothing tried it again with those first. Six capacitors and two pull-ups at a chip's row of
    supply pins, and a filter on each of its nearest inputs."""
    net = f"""U1 MCU_ST_STM32F0:STM32F072CBUx STM32F072CBU6 -
C1-C6 C "100n 16V" 0402
C7 C "10n 50V" 0402
C8 C "1u 16V" 0402
R1-R4 R 10k 0402
J1 {CON.format(4)}
+3V3: J1.1 U1.VDD U1.VDDA U1.VDDIO2 U1.VBAT C1.1 C2.1 C3.1 C4.1 C5.1 C6.1 R1.1 R2.1
GND: J1.2 U1.VSS U1.VSSA C1.2 C2.2 C3.2 C4.2 C5.2 C6.2 C7.2 C8.2 R3.2 R4.2
A: U1.PC13 R1.2 J1.3
B: U1.PC14 R2.2 J1.4
SENSE: U1.PA0 R3.1 C7.1
SENSE2: U1.PA1 R4.1 C8.1
NC: U1.*
"""
    assert not _issues(_design(work, net), "cap_far_from_pin", "floating_cap")
