"""design_from_netlist on a design of several sheets: what the FPGA computer (examples/fpga-computer) showed."""
from __future__ import annotations

import re
from pathlib import Path
from unittest import mock

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.checks import design_check as D
from kicad_mcp.design import netlist_design as ND
from kicad_mcp.sch import sch_autoplace as A

CON = "Connector_Generic:Conn_01x{0:02d} X Connector_PinHeader_2.54mm:PinHeader_1x{0:02d}_P2.54mm_Vertical"
TWO = f"""@one
J1 {CON.format(2)}
R1-R8 R 10k 0603
@two
J2 {CON.format(3)}
R11-R18 R 10k 0603
+5V: J1.1 R1.1
LINK: R8.2 J2.1
GND: J1.2 J2.3 R18.2
MID: R11.2 R12.1
J: J2.2 R11.1
""" + "\n".join(f"A{i}: R{i}.2 R{i + 1}.1" for i in range(1, 8)) + "\n" + "\n".join(f"B{i}: R{i}.2 R{i + 1}.1" for i in range(12, 18))


def test_an_intent_names_a_nets_label_without_its_sheet(work):
    """Mistake caught: the intent's loads and rails for a net inside one sheet (KiCad's /two/MID) refused or left
    unchecked, though the netlist that made it calls it MID; and one of two nets of that name taken without a word."""
    out = Path(work) / "d"
    ND.design_from_netlist(str(out), "d", TWO + '\nintent {"loads": {"MID": 0.1}, "nets": {"J": [0, 5]}}', pcb=False)
    sch = out / "d.kicad_sch"
    missing = []
    it = D.load_intent(None, str(sch), missing=missing)
    assert not missing and it["loads"] == {"two/MID": 0.1} and list(it["nets"]) == ["two/J"], (missing, it["loads"], it["nets"])
    one = out / "one.kicad_sch"
    one.write_text(one.read_text(encoding="utf-8").replace('"A3"', '"MID"'), encoding="utf-8")
    with pytest.raises(KeyError, match="more than one sheet.*one/MID.*two/MID"):
        D.load_intent({"loads": {"MID": 0.1}}, str(sch))


def test_sheets_drawn_side_by_side_are_the_ones_drawn_in_turn(work, monkeypatch):
    """Mistake caught: a sheet that comes out otherwise, or not at all, when each is drawn in a process of its own."""
    def drawn(name, least):
        monkeypatch.setattr(ND, "OWN_PROCESS", least)
        out = Path(work) / name
        r = ND.design_from_netlist(str(out), "d", TWO, pcb=False)
        assert r["erc"]["e"] == 0, r
        blank = lambda t: re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "", t)      # noqa: E731
        return {s: blank((out / f"{s}.kicad_sch").read_text(encoding="utf-8")) for s in ("one", "two")}
    assert drawn("together", 1) == drawn("in_turn", 10 ** 6)


def test_what_stops_one_sheet_is_said_with_its_name(work, monkeypatch):
    monkeypatch.setattr(ND, "OWN_PROCESS", 1)
    spec = {"path": str(Path(work) / "none.kicad_sch"), "nets": {}, "power": {}, "nc": [], "ports": [], "parts": 9}
    with pytest.raises(ValueError, match="sheet a: FileNotFoundError.*none.kicad_sch"):
        ND._draw({"a": spec, "b": spec})


def test_the_room_for_a_long_label_to_another_sheet_is_kept(work):
    """Mistake caught: 5 mm kept free before a pin whose label to another sheet is 25 mm long. A part was put there, the
    label found no room, and the whole design failed with it ("no free room to re-attach the global label")."""
    name = "A_RATHER_LONG_SIGNAL_NAME"
    net = f"@a\nJ1 {CON.format(8)}\n@b\nJ3 {CON.format(8)}\n" + "\n".join(f"{name}{i}: J1.{i} J3.{i}" for i in range(1, 9))
    out, seen = Path(work) / "r", []
    layout = A._layout
    with mock.patch.object(A, "_layout", side_effect=lambda parts, *a, **k: seen.append(parts) or layout(parts, *a, **k)):
        with mock.patch.object(ND, "OWN_PROCESS", 99):
            ND.design_from_netlist(str(out), "r", net, pcb=False)
    lanes = [b for parts in seen for p in parts if p.ref == "J1" for b in A._Item(p, 0, 0, 0, None).lanes.values()]
    assert len(lanes) == 8 and min(max(r - x, b - t) for x, t, r, b in lanes) >= len(name) * 1.27 * 0.8, lanes
