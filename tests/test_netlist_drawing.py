"""design_from_netlist draws what the drawing check accepts, on crowded chips too: what the FPGA computer (184 parts, a
121-ball FPGA) showed, each fault on the smallest sheet that has it."""
from __future__ import annotations

from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp import netlist_design as ND
from kicad_mcp import sch_autoplace as A
from kicad_mcp import sch_drawing_check as D
from kicad_mcp import sch_power as SP
from kicad_mcp import sch_router as R
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project
from kicad_mcp.sync import get_netlist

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
