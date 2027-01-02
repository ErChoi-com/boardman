"""The board, from its netlist, with boardman's own tools.    python make_board.py FOLDER [draw|place|route|finish]"""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("BOARDMAN", os.path.join(HERE, "../../..")))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "../design"))
import kicad_mcp  # noqa: E402,F401
import parts  # noqa: E402
from kicad_mcp.design import netlist_design, project  # noqa: E402
from kicad_mcp.pcb import board, board_shapes, guided_route, layout, pcb_extra, pcb_more, routing, rules  # noqa: E402
from kicad_mcp.sch import sch_project_more, schematic  # noqa: E402
from shape import ANTENNA, PLACE, board_edge  # noqa: E402

X0, Y0 = 150.0, 100.0


def at(x, y):
    return X0 + x, Y0 - y


def place(pcb):
    rules.set_design_rules(pcb, preset="jlcpcb")
    board_shapes.set_board_shape(pcb, "polygon", points_mm=[at(*p) for p in board_edge()])
    board.move_footprints(pcb, [{"ref": r, "x_mm": at(x, y)[0], "y_mm": at(x, y)[1], "rotation_deg": a} for r, (x, y, a) in PLACE.items()])
    pcb_more.set_items_locked(pcb, True, refs=list(PLACE))
    pads(pcb)
    return layout.auto_place(pcb, sides="top", seed=1, grid_mm=0.25, spacing_mm=0.1, effort=1)


def pads(pcb):
    """No copper under the radio board's antenna; the fine ground pads of the stick plugs join the copper by thin arms, or an iron can't heat them."""
    import pcbnew
    b = pcbnew.LoadBoard(pcb)
    w, y0, y1 = ANTENNA
    z = pcbnew.ZONE(b)
    z.SetIsRuleArea(True)
    z.SetZoneName("antenna")
    z.SetLayerSet(pcbnew.LSET.AllCuMask())
    z.SetDoNotAllowTracks(True)
    z.SetDoNotAllowVias(True)
    z.SetDoNotAllowPads(False)
    z.SetDoNotAllowFootprints(False)
    z.SetDoNotAllowZoneFills(True)
    o = z.Outline()
    o.NewOutline()
    for x, y in ((-w, y0), (w, y0), (w, y1), (-w, y1)):
        o.Append(pcbnew.VECTOR2I_MM(*at(x, y)))
    b.Add(z)
    b.Save(pcb)


def draw(folder):
    project.create_project(folder, "pocket")
    parts.make(os.path.join(folder, "pocket.kicad_pro"))
    intent = json.load(open(os.path.join(HERE, "../design/intent.json"), encoding="utf-8"))
    short = {"rails": {n.split("/")[-1]: v["max"] if isinstance(v, dict) else v for n, v in intent["rails"].items()},         # what the drawing takes: plain numbers
             "loads": {n.split("/")[-1]: v for n, v in intent["loads"].items()}}
    got = netlist_design.design_from_netlist(folder, "pocket", parts.netlist() + "intent " + json.dumps(short) + "\n")
    shutil.copy(os.path.join(HERE, "../design/intent.json"), folder)
    return got


def route(pcb):
    for net in ("VBAT", "/power/CELL+", "/rumble/MOTOR_L", "/rumble/MOTOR_R"):
        rules.set_net_class(pcb, "power", track_width_mm=0.4, clearance_mm=0.2, via_diameter_mm=0.6, via_drill_mm=0.3, nets=[net])
    for layer in ("B.Cu", "F.Cu"):
        routing.add_zone(pcb, "GND", layer=layer, clearance_mm=0.2, min_width_mm=0.2, fill=False)
    return guided_route.route_board(pcb, time_limit_s=float(os.environ.get("LIMIT", 300)))


WORDS = [("F.SilkS", 23.0, 10.4, "BATTERY", 1.0), ("F.SilkS", 25.6, 4.5, "+", 1.6), ("F.SilkS", 25.6, 8.1, "-", 1.6),
         ("F.SilkS", -44.0, -21.0, "L MOTOR", 1.0), ("F.SilkS", 43.0, -14.8, "R MOTOR", 1.0), ("F.SilkS", -43.0, 10.5, "LEFT STICK", 1.2), ("F.SilkS", 24.3, -11.0, "RIGHT STICK", 1.2),
         ("F.SilkS", 0.0, 6.0, "RADIO BOARD", 1.2), ("F.SilkS", 0.0, 17.0, "USB THIS END", 1.0), ("F.SilkS", 0.0, 3.8, "chip on top", 1.0), ("F.SilkS", 0.0, -8.0, "antenna:", 1.0), ("F.SilkS", 0.0, -10.0, "no metal here", 0.9),
         ("B.SilkS", -18.3, 23.6, "RESET", 1.0),
         ("B.SilkS", 30.0, 2.0, "boardman pocket pad lite", 1.8), ("B.SilkS", 30.0, -1.5, "rev 1", 1.4)]
# where a part's number stands, from its middle, when the usual place above it is taken
NUMBERS = {**{r: (3.4, 0) for r in ("C10", "R7", "R8", "C5", "R2", "R4", "R6")}, **{r: (-3.4, 0) for r in ("R1", "R3", "R5")}, "C1": (-2.0, 0), "D5": (0, 2.9), "R10": (0, 2.9),
           "J3": (0.2, 3.4), "J4": (0.2, 3.4), "D6": (2.4, 0), "D7": (-2.4, 0), "U3": (0, -3.5), "R15": (0, 1.5), "Q2": (0, -2.3), "Q3": (0, 2.3), "C2": (0, 1.5), "R16": (0, 1.5), "C19": (-3.2, 0)}


def finish(pcb):
    """Ground vias, every part's number where it can be read beside the part, and words where a person solders something."""
    import pcbnew
    by_hand = {"J5": "radio", "M1": "sticks", "M2": "sticks", "M3": "rumble", "M4": "rumble", "J2": "power", "U3": "radio"}           # holes for wires, places for sticks and radio board: nothing the factory fits
    for ref, sheet in by_hand.items():
        sch_project_more.set_symbol_flags(os.path.join(os.path.dirname(pcb), sheet + ".kicad_sch"), ref, in_bom=False)
    pcb_more.set_footprint_attributes(pcb, list(by_hand), exclude_from_bom=True, exclude_from_pos=True)
    got = pcb_extra.add_stitching_vias(pcb, "GND", pitch_mm=7, margin_mm=1, via_mm=0.6, drill_mm=0.3)
    b = pcbnew.LoadBoard(pcb)
    for f in b.GetFootprints():
        ref, r = f.GetReference(), f.Reference()
        r.SetVisible(ref[0] not in "HMJ" or ref in ("J3", "J4"))
        size = 1.0 if ref[0] in "UJQD" or ref[:2] == "SW" else 0.9
        r.SetTextSize(pcbnew.VECTOR2I_MM(size, size))
        r.SetTextThickness(pcbnew.FromMM(0.15))
        c = f.GetPosition()
        dx, dy = (0, 0) if ref[:2] == "SW" else NUMBERS.get(ref, (0, 1.5 if ref[0] in "RC" else 2.3))
        r.SetPosition(c + pcbnew.VECTOR2I_MM(dx, -dy))
        r.SetTextAngleDegrees(90 if ref in ("C1", "D6", "D7") else 0)
        r.SetKeepUpright(True)
    b.FindFootprintByReference("U8").Reference().SetPosition(pcbnew.VECTOR2I_MM(*at(PLACE["U8"][0], PLACE["U8"][1])))
    for layer, x, y, words, size in WORDS:
        t = pcbnew.PCB_TEXT(b)
        t.SetText(words)
        t.SetLayer(b.GetLayerID(layer))
        t.SetPosition(pcbnew.VECTOR2I_MM(*at(x, y)))
        t.SetTextSize(pcbnew.VECTOR2I_MM(size, size))
        t.SetTextThickness(pcbnew.FromMM(max(0.15, size * 0.15)))
        t.SetMirrored(layer == "B.SilkS")
        b.Add(t)
    b.Save(pcb)
    routing.fill_zones(pcb)
    return got


if __name__ == "__main__":
    folder, steps = sys.argv[1], sys.argv[2:] or ["draw", "place", "route", "finish"]
    pcb = os.path.join(folder, "pocket.kicad_pcb")
    for step in steps:
        print(step, json.dumps(draw(folder) if step == "draw" else globals()[step](pcb), default=str)[:3000], flush=True)
