"""arrange_symbols (and the tidy it shares) draws power symbols upright, ground down and supplies
up, whichever way the pin's stub runs, so its own result passes check_drawing.

Why: arranging two side buttons left their GND symbols turned 90 degrees on horizontal stubs, and
check_board's drawing section then failed the board on power_sideways (practice run, controller)."""
from __future__ import annotations

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project
from kicad_mcp.sch.sch_drawing_check import check_drawing
from kicad_mcp.sch.sch_tidy import arrange_symbols


def test_power_symbols_stay_upright_on_every_stub_direction(work):
    """catches: a ground or supply symbol turned to follow a horizontal stub, or one left pointing
    back along a vertical stub (sitting on its own wire) instead of the stub being jogged."""
    p = create_project(str(work / "pw"), "pw")
    sch = p["schematic"]
    SC.add_symbol(sch, "Switch:SW_Push", 60, 60, ref="SW1")    # pins left and right: horizontal stubs
    SC.add_symbol(sch, "Device:R", 100, 60, ref="R1", value="10k")   # pins top and bottom
    SC.connect_power(sch, "SW1.2", "GND")
    SC.label_pin(sch, "SW1.1", "BTN")
    SC.connect_power(sch, "R1.1", "GND")      # ground above the part: its stub runs up
    SC.connect_power(sch, "R1.2", "+3V3")     # supply below the part: its stub runs down
    SC.add_symbol(sch, "Device:R", 140, 60, ref="R2", value="10k")
    SC.connect_power(sch, "R2.1", "VEE")      # KiCad draws VSS and VEE pointing up, whatever the name says:
    SC.connect_power(sch, "R2.2", "VSS")      # the direction comes from the symbol, not its name
    arrange_symbols(sch, ["SW1", "R1", "R2"], layout="row", x_mm=50.8, y_mm=50.8, spacing_mm=7.62)
    res = check_drawing(sch)
    assert res["passed"], res   # no power_sideways, and a jogged symbol clear of the part
