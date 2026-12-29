"""The board, from its netlist, with boardman's own tools and nothing else.

  python make_board.py FOLDER [SEED]             all of it (about twenty minutes): FOLDER/board is the KiCad project
  python make_board.py FOLDER SEED finish        only the last steps, on a routed board"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("BOARDMAN", os.path.join(HERE, "../../..")))
import kicad_mcp  # noqa: E402,F401
from kicad_mcp.design import netlist_design  # noqa: E402
from kicad_mcp.pcb import board, board_shapes, guided_route, layout, pcb_extra, pcb_models_stackup, pcb_more, routing, rules  # noqa: E402

SIZE, HOLES = 36, 30.5
# JLC06161H-3313, the 1.6 mm six-layer stackup JLCPCB lists as standard
FOILS = [0.035, 0.0152, 0.0152, 0.0152, 0.0152, 0.035]
BETWEEN = [(0.0994, 4.1, "prepreg", "3313"), (0.55, 4.6, "core", "FR4"), (0.1088, 4.16, "prepreg", "2116"),
           (0.55, 4.6, "core", "FR4"), (0.0994, 4.1, "prepreg", "3313")]
BELOW = ["J6", "J7", "JP1", "U2", "U3", *(f"TP{n}" for n in range(1, 13))]     # the ESC's plugs, the supplies, the solder pads
ABOVE = ["U7", "U8", "U9", "U10"]


def draw(folder):
    text = open(os.path.join(HERE, "../design/flightcore.net"), encoding="utf-8").read()
    intent = json.load(open(os.path.join(HERE, "../board/intent.json"), encoding="utf-8"))
    netlist_design.design_from_netlist(folder, "flightcore", text.rstrip() + "\nintent " + json.dumps(intent) + "\n")
    pcb = os.path.join(folder, "flightcore.kicad_pcb")
    pcb_models_stackup.set_stackup(pcb, copper_layers=6, copper_finish="ENIG", copper_thickness_mm=FOILS, dielectrics=[
        {"index": i, "thickness_mm": t, "epsilon_r": e, "type": k, "material": m} for i, (t, e, k, m) in enumerate(BETWEEN, 1)])
    rules.set_design_rules(pcb, preset="jlcpcb", min_clearance_mm=0.1, min_track_width_mm=0.1, min_via_diameter_mm=0.4,
                           min_via_annular_width_mm=0.1, min_through_hole_mm=0.2, min_hole_clearance_mm=0.2,
                           min_hole_to_hole_mm=0.2, min_copper_edge_clearance_mm=0.3)
    rules.set_net_class(pcb, "Default", track_width_mm=0.1, clearance_mm=0.1, via_diameter_mm=0.4, via_drill_mm=0.2)
    board_shapes.set_board_shape(pcb, "rect", x_mm=100, y_mm=100, width_mm=SIZE, height_mm=SIZE, corner_radius_mm=3)
    a, z = 100 + (SIZE - HOLES) / 2, 100 + (SIZE + HOLES) / 2
    board.move_footprints(pcb, [{"ref": f"H{i}", "x_mm": x, "y_mm": y} for i, (x, y) in enumerate(((a, a), (z, a), (z, z), (a, z)), 1)])
    pcb_more.set_items_locked(pcb, True, refs=["H1", "H2", "H3", "H4"])
    return pcb


def place(pcb, seed):
    return layout.auto_place(pcb, sides="both", seed=seed, grid_mm=0.25, spacing_mm=0.05, effort=1, rules={"apart_weight": 20, "together_weight": 5}, constraints={
        "side": {**dict.fromkeys(BELOW, "bottom"), **dict.fromkeys(ABOVE, "top")},
        "together": [["TP1", "R1", "D1", "TP2", "U1"]],         # battery pads, shunt, clamp, monitor
        "apart": [{"refs": [s, coil], "min_mm": 9} for s in ("U8", "U9") for coil in ("L1", "L2")]})


def route(pcb):
    for net, layer in (("GND", "In1.Cu"), ("GND", "In4.Cu"), ("+3V3", "In3.Cu")):
        routing.add_zone(pcb, net, layer=layer, clearance_mm=0.15, min_width_mm=0.15, fill=False)
    return guided_route.route_board(pcb, plan={"global": {"layers": ["F.Cu", "In2.Cu", "B.Cu"], "time_budget_s": 300},
                                               "diff_pairs": [{"p": "USB_D_P", "n": "USB_D_N", "gap": 0.127, "width": 0.116}]})


def finish(pcb):
    """What is left of both outsides poured: the supplies first, which widens them, off the board's edge and the screw heads; then
    ground, joined by vias. The pressure sensor's pads 0.03 mm smaller all round, as KiCad's own footprint leaves 0.13 mm
    between them and JLCPCB wants 0.15. Words where they help someone with a soldering iron."""
    round_a_screw = [(1, 6.1), (2.75, 6.4), (5.4, 5.4), (6.4, 2.75), (6.1, 1)]      # from the board's corner, 3.4 mm and more from the hole's middle
    inside = [[100 + x, 100 + y] for x, y in round_a_screw]
    inside += [[100 + SIZE - y, 100 + x] for x, y in round_a_screw] + [[100 + SIZE - x, 100 + SIZE - y] for x, y in round_a_screw]
    inside += [[100 + y, 100 + SIZE - x] for x, y in round_a_screw]
    for layer in ("F.Cu", "B.Cu"):
        for order, (net, area) in enumerate((("GND", None), ("+10V", inside), ("VBAT_IN", inside), ("+BATT", inside))):
            routing.add_zone(pcb, net, layer=layer, polygon_mm=area, clearance_mm=0.15, min_width_mm=0.15, priority=order, fill=False)
            pcb_more.edit_zone(pcb, net=net, layer=layer, pad_connection="none")      # the pads have their own tracks and vias
    for pads, size in (((1, 2, 6, 7), [0.385, 0.33]), ((3, 4, 5, 8, 9, 10), [0.33, 0.385])):
        pcb_more.edit_pad(pcb, [f"U10.{n}" for n in pads], size_mm=size)
    routing.fill_zones(pcb)
    print(pcb_extra.add_stitching_vias(pcb, "GND", pitch_mm=3, margin_mm=1, via_mm=0.4, drill_mm=0.2))
    layout.tidy_silkscreen(pcb)         # cuts the USB socket's lines at the board's edge; the words come next
    subprocess.run([sys.executable, os.path.join(HERE, "labels.py"), pcb], check=True)
    models = os.path.join(os.path.dirname(pcb), "3dmodels")         # KiCad's packages have no model of this USB socket
    os.makedirs(models, exist_ok=True)
    wrl = "USB_C_Receptacle_HRO_TYPE-C-31-M-12.wrl"
    shutil.copy(os.path.join(HERE, "../../gamepad-two-stick/board/3dmodels", wrl), models)
    pcb_models_stackup.set_3d_model(pcb, "J1", path="${KIPRJMOD}/3dmodels/" + wrl, replace=True)
    routing.fill_zones(pcb)


if __name__ == "__main__":
    folder, seed = os.path.join(os.path.abspath(sys.argv[1]), "board"), int(sys.argv[2]) if len(sys.argv) > 2 else 6
    if sys.argv[3:] == ["finish"]:
        finish(os.path.join(folder, "flightcore.kicad_pcb"))
    else:
        pcb = draw(folder)
        got = place(pcb, seed)
        print("placed:", got["sides"], "without a place:", got["unplaced"])
        got = route(pcb)
        print(f"routed: {got['routed']} of {got['total']}", got.get("crosses_planes", ""), got["failed"])
        finish(pcb)
