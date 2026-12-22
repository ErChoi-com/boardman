"""The drawing check sees what a reader sees: the title block, the frame, and texts as wide as
KiCad draws them (found by eye on the SenseNode sheet, where the check had reported nothing)."""
from __future__ import annotations

import itertools

import kicad_mcp  # noqa: F401
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project
from kicad_mcp.sch_drawing_check import TEXT_ROOM, check_drawing
from kicad_mcp.sch_text import page, text_width

_n = itertools.count()


def _fresh(work):
    return create_project(str(work / f"p{next(_n)}"), "t")["schematic"]


def _kinds(sch, kind):
    return [i["what"] for i in check_drawing(sch)["issues"] if i["kind"] == kind]


def test_text_widths_are_kicads():
    """Measured with KiCad 10.0.9 at 1.27 mm (bounding box of the drawn text). The flat 0.72 per
    character used before gave 4.6 mm for SWDIO."""
    for text, mm in (("SWDIO", 6.06), ("STM32F103C8T6", 15.62), ("I2C_SCL", 7.76), ("UART_TX", 8.0), ("SWD_UART", 9.75)):
        assert abs(text_width(text) - mm) < 0.35, (text, text_width(text), mm)
    assert abs(text_width("SWDIO", 2.54) - 2 * text_width("SWDIO")) < 1e-9
    assert text_width("~{RESET}") == text_width("RESET") and text_width("") == 0


def test_page_geometry_of_the_default_sheet():
    pg = page('(kicad_sch (paper "A4"))')
    assert pg["frame"] == (12.0, 12.0, 285.0, 198.0) and pg["title_block"] == (177.0, 166.0, 285.0, 198.0)
    assert page('(paper "A3")')["size"] == (420, 297) and page('(paper "A4" portrait)')["size"] == (210, 297)
    assert page('(paper "User" 300 200)')["size"] == (300.0, 200.0) and page("")["paper"] == "A4"


def test_a_part_in_the_title_block_or_off_the_frame_is_told(work):
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 101.6, 101.6, ref="R1")
    assert _kinds(sch, "in_title_block") == [] and _kinds(sch, "outside_frame") == []
    SC.add_symbol(sch, "Device:R", 228.6, 180.34, ref="R2")          # inside the title block
    SC.add_symbol(sch, "Device:R", 7.62, 101.6, ref="R3")            # left of the frame
    SC.add_wire(sch, [[200.66, 170.18], [210.82, 170.18]])           # a wire in the title block
    told = _kinds(sch, "in_title_block")
    assert len(told) == 1 and "R2" in told[0] and "wires" in told[0] and "R1" not in told[0] and "R3" not in told[0], told
    out = _kinds(sch, "outside_frame")
    assert len(out) == 1 and "R3" in out[0] and "R2" not in out[0], out


def test_a_label_beside_a_foreign_wire_is_told_and_on_its_own_wire_is_not(work):
    """SWDIO's text ended on the wire of the next pin. A label's own wire runs right under it."""
    sch = _fresh(work)
    SC.add_wire(sch, [[101.6, 101.6], [127.0, 101.6]])
    SC.add_label(sch, "SWDIO", 104.14, 101.6)
    assert _kinds(sch, "text_overlap") == []
    end = 104.14 + text_width("SWDIO") + 0.3
    SC.add_wire(sch, [[end + TEXT_ROOM / 2, 96.52], [end + TEXT_ROOM / 2, 100.33]])   # stops above the label's wire
    told = _kinds(sch, "text_overlap")
    assert len(told) == 1 and "SWDIO" in told[0] and "wire" in told[0], told

    sch = _fresh(work)
    SC.add_wire(sch, [[101.6, 101.6], [127.0, 101.6]])
    SC.add_label(sch, "SWDIO", 104.14, 101.6)
    SC.add_wire(sch, [[end + 2.54, 96.52], [end + 2.54, 100.33]])                     # a grid step further: clear
    assert _kinds(sch, "text_overlap") == []


def test_a_power_symbols_text_on_another_parts_pin_is_told(work):
    """GND's text lay on the crystal's pin. Here a GND symbol stands above a resistor's pin so that
    its name, drawn under the symbol, lands on the pin's line."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 101.6, 101.6, ref="R1", rotation_deg=90)     # pins left and right
    pin = min(SC.get_symbol_pins(sch, "R1"), key=lambda p: p["x_mm"])
    SC.add_symbol(sch, "power:GND", pin["x_mm"] + 0.635, pin["y_mm"] - 3.81, ref="#PWR01")
    told = [t for t in _kinds(sch, "text_overlap") if " on the pin " in t]
    assert len(told) == 1 and pin["pin"] in told[0] and "#PWR01 Value" in told[0], _kinds(sch, "text_overlap")
