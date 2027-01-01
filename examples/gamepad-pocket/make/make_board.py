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
from shape import INSET, PLACE, SCREWS, outline  # noqa: E402

X0, Y0 = 150.0, 100.0


def at(x, y):
    return X0 + x, Y0 - y


def place(pcb):
    rules.set_design_rules(pcb, preset="jlcpcb")
    board_shapes.set_board_shape(pcb, "polygon", points_mm=[at(*p) for p in outline(-INSET)])
    board.move_footprints(pcb, [{"ref": r, "x_mm": at(x, y)[0], "y_mm": at(x, y)[1], "rotation_deg": a} for r, (x, y, a) in PLACE.items()])
    pcb_more.set_items_locked(pcb, True, refs=list(PLACE))
    pads(pcb)
    return layout.auto_place(pcb, sides="top", seed=1, grid_mm=0.25, spacing_mm=0.1, effort=1)


def pads(pcb):
    """The motion sensor's pads are 0.15 mm apart, and the fine ground pads of the sockets join the copper in full."""
    import pcbnew
    b = pcbnew.LoadBoard(pcb)
    for p in b.FindFootprintByReference("U7").Pads():
        p.SetLocalClearance(pcbnew.FromMM(0.15))
    for p in [p for r in ("J1", "J3", "J4") for p in b.FindFootprintByReference(r).Pads()]:
        if p.GetNetname() == "GND" and p.GetNumber() not in ("SH", "MP"):
            p.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_FULL)
    for dx in (-0.45, 0.45):                # the charger's heat goes through its middle to the copper on the back
        for dy in (-0.45, 0.45):
            v = pcbnew.PCB_VIA(b)
            v.SetPosition(pcbnew.VECTOR2I_MM(*at(PLACE["U1"][0] + dx, PLACE["U1"][1] + dy)))
            v.SetDrill(pcbnew.FromMM(0.3))
            v.SetWidth(pcbnew.FromMM(0.6))
            v.SetNet(b.FindNet("GND"))
            b.Add(v)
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
    for net in ("VBUS", "VSYS", "VBAT", "CELL+"):
        rules.set_net_class(pcb, "power", track_width_mm=0.4, clearance_mm=0.2, via_diameter_mm=0.6, via_drill_mm=0.3, nets=[net])
    for layer in ("B.Cu", "F.Cu"):
        routing.add_zone(pcb, "GND", layer=layer, clearance_mm=0.2, min_width_mm=0.2, fill=False)
    return guided_route.route_board(pcb, plan={"diff_pairs": [{"p": "USB_D+", "n": "USB_D-", "gap": 0.2, "width": 0.25}]}, time_limit_s=float(os.environ.get("LIMIT", 300)))


WORDS = [("F.SilkS", 31.9, 6.5, "+", 1.0), ("F.SilkS", 31.9, 4.5, "-", 1.0), ("F.SilkS", 26.5, 11.2, "BATTERY", 1.0),
         *(("B.SilkS", -13.6, -13.5 - 2.54 * i, t, 0.9) for i, t in enumerate(("3V3", "DIO", "CLK", "RST", "GND"))),
         ("F.SilkS", -44.8, -13.8, "L MOTOR", 1.0), ("F.SilkS", 44.8, -13.8, "R MOTOR", 1.0), ("F.SilkS", -55.0, -8.8, "L STICK", 0.9), ("F.SilkS", 6.9, 1.2, "R STICK", 0.9),
         ("F.SilkS", -7.4, 27.2, "STATUS", 0.8), ("F.SilkS", 7.4, 27.2, "CHARGE", 0.8),
         ("B.SilkS", 0.0, 6.0, "boardman pocket pad", 2.4), ("B.SilkS", 0.0, 2.0, "rev 1", 1.5)]


def finish(pcb):
    """Ground vias all over, the small part numbers off where there is no room, and words where a person solders or plugs something in."""
    import pcbnew
    by_hand = ["J5", "M1", "M2", "M3", "M4"]                     # the programming holes, the sticks, the motors: nothing for the factory
    sheets = {"J5": "radio", "M1": "sticks", "M2": "sticks", "M3": "rumble", "M4": "rumble"}
    for ref in by_hand:
        sch_project_more.set_symbol_flags(os.path.join(os.path.dirname(pcb), sheets[ref] + ".kicad_sch"), ref, in_bom=False)
    pcb_more.set_footprint_attributes(pcb, by_hand, exclude_from_bom=True, exclude_from_pos=True)
    # JLCPCB's own drawing of this battery plug lies as KiCad's does, so the usual half turn for plugs of this kind would be wrong
    schematic.set_symbol_field(os.path.join(os.path.dirname(pcb), "power.kicad_sch"), "J2", "JLC Rotation Offset", "0")
    pcb_more.set_footprint_field(pcb, "J2", "JLC Rotation Offset", "0")
    got = pcb_extra.add_stitching_vias(pcb, "GND", pitch_mm=7, margin_mm=1, via_mm=0.6, drill_mm=0.3)
    layout.tidy_silkscreen(pcb)
    b = pcbnew.LoadBoard(pcb)
    for g in list(b.FindFootprintByReference("J3").GraphicalItems()):          # its outline comes within half a millimetre of the board's edge
        if g.GetLayer() == pcbnew.F_SilkS:
            b.FindFootprintByReference("J3").Remove(g)
    for f in b.GetFootprints():
        if f.GetReference()[0] in "RCQDMHJ" or f.GetReference()[:2] in ("TH", "SW"):        # the machine places these: their numbers stay on the drawing layer
            f.Reference().SetVisible(False)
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
