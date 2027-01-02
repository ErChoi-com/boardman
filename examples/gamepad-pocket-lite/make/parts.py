"""The parts KiCad's libraries don't have: symbols and footprints, into the project's own library."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../design"))
from pins import MUX, MUX_PINS, NETS, OTHERS, PADS  # noqa: E402

STICK = """(footprint "Stick_JoyCon" (version 20240108) (generator "boardman") (layer "F.Cu")
  (descr "Joy-Con stick lying on the board: nothing to solder, the case holds it. Its flat cable leaves to the right at y = 12.7. Measured from Adafruit's 5628 model")
  (property "Datasheet" "measured from Adafruit's 5628 model and two open boards that use the stick (scaffold, LoChord)" (at 0 0 0) (layer "F.Fab") (hide yes) (effects (font (size 1 1) (thickness 0.15))))
  (attr exclude_from_pos_files exclude_from_bom allow_missing_courtyard)
  (fp_text reference "REF**" (at 0 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))
  (fp_text value "Joy-Con stick" (at 0 2) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))
  (fp_rect (start -6.5 -9.2) (end 9.2 9.2) (stroke (width 0.15) (type dash)) (fill none) (layer "F.SilkS"))
  (fp_line (start 2 11.2) (end 18.2 11.2) (stroke (width 0.15) (type dash)) (layer "F.SilkS"))
  (fp_line (start 2 14.2) (end 18.2 14.2) (stroke (width 0.15) (type dash)) (layer "F.SilkS"))
  (fp_rect (start -6.5 -9.3) (end 9.5 9.3) (stroke (width 0.05) (type default)) (fill none) (layer "F.CrtYd"))
  (fp_rect (start -1 9.6) (end 18 14.3) (stroke (width 0.1) (type default)) (fill none) (layer "F.Fab"))
)
"""


def make(project):
    import pcbnew
    from kicad_mcp.kicad.paths import FOOTPRINT_DIR
    from kicad_mcp.lib import custom_parts as own
    lib = dict(library="pocket_lib", overwrite=True)
    kind = {"GND": "power_in", "B-": "power_in", "B+": "power_in", "RAW": "power_in", "VCC": "power_in", "RST": "input"}      # its pins swing to VCC, the 3.3 V it makes itself
    pins = [{"number": str(n), "name": OTHERS.get(n) or PADS[n], "type": kind.get(OTHERS.get(n), "bidirectional"), "side": "left" if n < 14 else "right"} for n in range(1, 27)]
    own.create_symbol(project, "ProMicro_nRF52840", pins, footprint="pocket_lib:ProMicro_nRF52840", datasheet="https://docs.zephyrproject.org/latest/boards/others/promicro_nrf52840/doc/index.html",
                      description="Ready-made radio board with Nordic's nRF52840, USB-C socket and battery charger; also sold as SuperMini or nice!nano compatible", **lib)
    own.create_symbol(project, "HAL403SO", [{"number": "1", "name": "VDD", "type": "power_in"}, {"number": "2", "name": "GND", "type": "power_in"},
                                            {"number": "3", "name": "OUT", "type": "output"}], footprint="pocket_lib:SOT-23_HAL403SO",
                      description="Linear hall sensor, 1.6 to 3.6 V, out in proportion to the supply", datasheet="https://www.lcsc.com/product-detail/C42387470.html", **lib)
    own.create_footprint(project, "ProMicro_nRF52840", [{"number": str(i + 1 + 13 * (x > 0)), "type": "tht", "x_mm": x, "y_mm": round(-15.24 + 2.54 * i, 2), "w_mm": 1.6, "h_mm": 1.6, "drill_mm": 1.0}
                                                        for x in (-7.62, 7.62) for i in range(13)], body_mm=[17.8, 33.0],
                         description="Pro Micro nRF52840 lying flat, USB at the top: two rows of 13 holes, 15.24 mm apart, 2.54 mm from hole to hole",
                         datasheet="https://www.elecrow.com/pro-micro-nrf52840-development-board-compatible-with-nice-nano-v2-0.html (size); order of the holes from Zephyr's photo of the board", **lib)
    own.create_footprint(project, "FPC_HCTL_HC-FPC-05-09_1x05_P0.5mm", [{"number": str(i + 1), "x_mm": a, "y_mm": -1.4, "w_mm": 0.3, "h_mm": 1.1} for i, a in enumerate((-1, -0.5, 0, 0.5, 1))]
                         + [{"number": "MP", "x_mm": a, "y_mm": 1.25, "w_mm": 0.6, "h_mm": 0.9} for a in (-2.1, 2.1)], body_mm=[4.8, 2.3],
                         description="HCTL HC-FPC-05-09, 5 contacts at 0.5 mm, 1 mm high, pads 0.3 mm longer than usual so that a slip can be put right with an iron. The flex goes in from the side of the two outer pads, lid at the other side",
                         datasheet="https://www.lcsc.com/product-detail/C5213747.html (pads as on KiCad's own demo board RoyalBlue54L-Feather, made longer)", **lib)
    pretty = os.path.join(os.path.dirname(project) if project.endswith(".kicad_pro") else project, "pocket_lib.pretty")
    with open(os.path.join(pretty, "Stick_JoyCon.kicad_mod"), "w", encoding="utf-8") as f:
        f.write(STICK)
    # a SOT-23 numbered the maker's way: the lone leg is 2, ground, where KiCad's has 3
    f = pcbnew.FootprintLoad(os.path.join(FOOTPRINT_DIR, "Package_TO_SOT_SMD.pretty"), "SOT-23_Handsoldering")
    for p in f.Pads():
        p.SetNumber({"1": "1", "2": "3", "3": "2"}[p.GetNumber()])
    f.SetFPID(pcbnew.LIB_ID("pocket_lib", "SOT-23_HAL403SO"))
    f.SetLibDescription("HAL403SO: 1 supply, 3 out, and the lone leg is 2, ground. Long pads for an iron")
    f.SetField("Datasheet", "Hallwee HAL403S data sheet V1.0, drawings on pages 1 and 5: https://www.lcsc.com/product-detail/C42387470.html")
    pcbnew.FootprintSave(pretty, f)


def netlist():
    """The circuit with the radio board's holes and the switch chip's legs in it."""
    text = open(os.path.join(HERE, "../design/pocket.net"), encoding="utf-8").read().rstrip() + "\n"
    text += "".join(f"{net}: U3.{hole}\n" for hole, net in NETS.items())
    return text + "".join(f"{net}: U8.{MUX_PINS[i]}\n" for net, i in MUX.items())
