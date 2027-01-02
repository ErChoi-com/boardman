"""The parts KiCad's libraries don't have: symbols and footprints, into the project's own library."""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../design"))
from pins import NETS, OTHERS, PADS  # noqa: E402

STICK_HOLES = ((11.05, 7.05), (-7.0, -9.15))        # from the stick's middle, y down; the flex leaves to the right at y = 12.7


def make(project):
    from kicad_mcp.lib import custom_parts as own
    lib = dict(library="pocket_lib", overwrite=True)
    kind = {"GND": "power_in", "VDD": "power_in", "VDDH": "power_in", "VBUS": "power_in"}
    left = [5, 19, 21, 23, 24, 25, 26, 27, 29, 31, 37, 39]
    pins = [{"number": str(n), "name": OTHERS[n], "type": kind.get(OTHERS[n], "bidirectional"), "side": "left"} for n in left]
    pins += [{"number": str(n), "name": PADS[n], "type": "bidirectional", "side": "right"} for n in sorted(PADS)]
    own.create_symbol(project, "E73-2G4M08S1C", pins, footprint="pocket_lib:E73-2G4M08S1C", description="Ebyte radio module with Nordic's nRF52840 and a ceramic antenna",
                      datasheet="https://www.ebyte.com/pdf-down.aspx?id=445", **lib)
    own.create_symbol(project, "HAL403SO", [{"number": "1", "name": "VDD", "type": "power_in"}, {"number": "2", "name": "GND", "type": "power_in"},
                                            {"number": "3", "name": "OUT", "type": "output"}], footprint="Package_TO_SOT_SMD:SOT-23-3",
                      description="Linear hall sensor, 1.6 to 3.6 V, out in proportion to the supply", datasheet="https://www.lcsc.com/product-detail/C42387470.html", **lib)
    x = [-1, -0.5, 0, 0.5, 1]
    own.create_footprint(project, "FPC_HCTL_HC-FPC-05-09_1x05_P0.5mm", [{"number": str(i + 1), "x_mm": a, "y_mm": -1.25, "w_mm": 0.3, "h_mm": 0.8} for i, a in enumerate(x)]
                         + [{"number": "MP", "x_mm": a, "y_mm": 1.25, "w_mm": 0.4, "h_mm": 0.8} for a in (-2, 2)], body_mm=[4.8, 2.3],
                         description="HCTL HC-FPC-05-09, 5 contacts at 0.5 mm, 1 mm high, the flex goes in from the side of the two outer pads, lid at the other side",
                         datasheet="https://www.lcsc.com/product-detail/C5213747.html (pads as on KiCad's own demo board RoyalBlue54L-Feather)", **lib)
    own.create_footprint(project, "SW_Alps_SKRB", [{"number": n, "x_mm": a, "y_mm": b, "w_mm": 1.0, "h_mm": 0.9} for n, b in (("1", -1.95), ("2", 1.95)) for a in (-1.925, 1.925)],
                         body_mm=[4.8, 4.8], description="Alps SKRB flat push switch, 4.8 mm, 0.55 mm high, 2 million presses",
                         datasheet="https://tech.alpsalpine.com/e/products/detail/SKRBAGE010/ (pads as on the Game Bub handheld)", **lib)
    own.create_footprint(project, "Stick_JoyCon", [{"number": "", "type": "npth", "x_mm": a, "y_mm": b, "w_mm": 1.6, "h_mm": 1.6, "drill_mm": 1.6} for a, b in STICK_HOLES],
                         body_mm=[18.0, 18.0], description="Joy-Con stick lying on the board: the case's pins go through its two ears into these holes",
                         datasheet="measured from Adafruit's 5628 model and two open boards that use the stick (scaffold, LoChord)", **lib)
    pretty = os.path.join(os.path.dirname(project) if project.endswith(".kicad_pro") else project, "pocket_lib.pretty")
    shutil.copy(os.path.join(HERE, "../parts/E73-2G4M08S1C.kicad_mod"), pretty)


def netlist():
    """The circuit with the module's pads in it."""
    text = open(os.path.join(HERE, "../design/pocket.net"), encoding="utf-8").read()
    for pad, net in NETS.items():
        text = text.replace(f"U3.@{net}\n", f"U3.{pad}\n")
    text = text.rstrip() + "\n" + "".join(f"{net}: U3.{pad}\n" for pad, net in NETS.items())
    spare = [f"U3.{n}" for n in PADS if n not in NETS]
    return text + (f"NC: {' '.join(spare)}\n" if spare else "")
