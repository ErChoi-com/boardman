"""NodeX-F407 board: the PCB stages after build.py has drawn the schematic.

    python pcb.py [stage ...]     stages: setup place route finish (default: all), on NodeX-F407/ beside this file

setup   sync the schematic onto the board, 4-layer JLC stack, 115 x 90 mm outline with M3 holes in
        the corners, net classes (power, 3V3 rails, USB)
place   the converters, the motor driver and the plugs where FIXED has them, everything else by the placer inside
        its sheet's area of the floorplan
route   GND planes on In1 and B.Cu, +3V3 on In2, then the router: crystal, power and motor nets first
finish  copper for the motor current and the regulators' heat, ground vias, silkscreen tidied clear of pads and parts,
        and the JLCPCB order package
Each stage prints what it did as JSON; run them one at a time to look at the board in between."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import build  # noqa: E402
import pcbnew  # noqa: E402  (boardman finds KiCad's)
from kicad_mcp.pcb import board, layout, pcb_extra, pcb_more, rules, routing, guided_route  # noqa: E402
from kicad_mcp.output import fab  # noqa: E402
from kicad_mcp.pcb.pcb_models_stackup import set_stackup  # noqa: E402
from kicad_mcp.design.sync import sync_pcb_from_schematic  # noqa: E402
from kicad_mcp.app import load, mm  # noqa: E402

X0, Y0, W, H = 100.0, 50.0, 115.0, 90.0  # board outline, mm
EDGE_LINE = [[X0, Y0], [X0 + W, Y0], [X0 + W, Y0 + H], [X0, Y0 + H]]
HOLE_INSET = 4.0

# floorplan: each sheet's parts stay in its area (x0, y0, x1, y1 on the board)
AREAS = {
    "/power/":   (X0 + 1, Y0 + 1, X0 + 61, Y0 + 55),
    "/usb_can/": (X0 + 1, Y0 + 55, X0 + 44, Y0 + H - 1),
    "/mcu/":     (X0 + 48, Y0 + 26, X0 + 88, Y0 + 71),
    "/local/":   (X0 + 48, Y0 + 26, X0 + 88, Y0 + 71),
    "/analog/":  (X0 + 61, Y0 + 1, X0 + W - 1, Y0 + 26),
    "/motor/":   (X0 + 86, Y0 + 26, X0 + W - 1, Y0 + 71),
    "/io/":      (X0 + 44, Y0 + 71, X0 + W - 1, Y0 + H - 1),
}
# and these in a smaller one, by what they serve
NEAR = {
    ("Q1", "R1", "DZ1", "F1", "D1", "TP1"): (X0 + 1, Y0 + 28, X0 + 13.5, Y0 + 55),        # behind the 12 V plug
    ("R2", "R3"): (X0 + 25, Y0 + 1, X0 + 61, Y0 + 28),                                    # U3's divider
    ("F2", "D4"): AREAS["/motor/"],          # the motor supply's fuse and clamp, beside the chip they protect
    ("D5",): (X0 + 19, Y0 + H - 11, X0 + 29.3, Y0 + H - 1),                               # the CAN plug's clamp
}
# placed by hand, then locked: x, y and rotation
FIXED = {
    # what a cable plugs into from the left, its opening on the edge, by the outlines in the footprints
    "J1": (X0 + 10.5, Y0 + 18, 270),         # 12 V in: body from 2 mm behind the pins to 10 mm before them
    "J4": (X0 + 3.65, Y0 + 66, 270),         # USB-C: the shell's front is 3.65 mm from the middle
    # each converter in the order its current takes, left to right: chip, diode and input capacitor, coil, output
    "U3": (X0 + 20, Y0 + 9.5, 180), "D3": (X0 + 33.5, Y0 + 9, 90), "C2": (X0 + 32.8, Y0 + 15, 0),
    "C6": (X0 + 29.5, Y0 + 22.4, 0), "L2": (X0 + 42.2, Y0 + 10.5, 0), "C7": (X0 + 54.3, Y0 + 9, 270),
    "C8": (X0 + 54.3, Y0 + 5.2, 0),
    "U2": (X0 + 20.5, Y0 + 36, 180), "D2": (X0 + 34, Y0 + 35.5, 90), "C1": (X0 + 28.5, Y0 + 46.2, 0),
    "L1": (X0 + 42.7, Y0 + 36.5, 0), "C4": (X0 + 43, Y0 + 46, 270),
    "C3": (X0 + 32.5, Y0 + 40.4, 0), "C5": (X0 + 50.2, Y0 + 37, 270),
    "U4": (X0 + 40, Y0 + 58.3, 270), "C9": (X0 + 33.5, Y0 + 55, 180), "C10": (X0 + 46.2, Y0 + 60.5, 0),
    # the motor driver with its outputs towards the motors' plug
    "U11": (X0 + 94, Y0 + 38, 180), "C54": (X0 + 87, Y0 + 34.5, 180), "J8": (X0 + 112.5, Y0 + 42, 180), "J9": (X0 + 112.5, Y0 + 51.5, 0),
    "J5": (X0 + 31, Y0 + H - 2.5, 90),       # CAN, on the bottom edge
}
# the names of these pins go on the silkscreen, and no part where they stand
LABELS = {"J1": {"1": "+12V", "2": "GND"}, "J5": {"1": "CANH", "2": "CANL", "3": "GND"},
          "J8": {"1": "A+", "2": "A-", "3": "B-", "4": "B+"}, "J9": {"1": "3V3", "2": "GND", "3": "ENCA", "4": "ENCB"}}
LABEL_ROOM = [[X0 + 13, Y0 + 16.5, X0 + 19, Y0 + 25], [X0 + W - 10, Y0 + 49, X0 + W - 4.5, Y0 + 61],
              [X0 + 29.5, Y0 + H - 10, X0 + 38, Y0 + H - 4.5]]
# the motor outputs, drawn by hand with nothing in their way: 0.4 mm out between U11's pins, then 0.8 mm to J8
MOTOR = {"MOT_A_P": [(96.9, 39.625), (98.2, 39.625), (100.575, 42), (112.5, 42)],
         "MOT_A_N": [(96.9, 38.325), (98.2, 38.325), (99.335, 39.46), (112.5, 39.46)],
         "MOT_B_N": [(96.9, 37.675), (98.2, 37.675), (98.955, 36.92), (112.5, 36.92)],
         "MOT_B_P": [(96.9, 36.375), (98.2, 36.375), (100.195, 34.38), (112.5, 34.38)]}
SENSE = [[(96.9, y), (94, y)] for y in (38.975, 37.025)]  # AISEN and BISEN, to the ground under U11: a motor's current too
MOTOR_ROOM = [X0 + 97.2, Y0 + 33, X0 + W - 4.5, Y0 + 43.4]
# headers on their edge (x0, y0, x1, y1), sized from their courtyards, clear of the corner holes
EDGE = {
    "J6": (X0 + 63, Y0, X0 + 87, Y0 + 7),            # analog in (3.6 x 16.3), top edge
    "J7": (X0 + 87, Y0, X0 + W - 9, Y0 + 7),         # ADS in, top edge
    "J10": (X0 + 46, Y0 + H - 10, X0 + 80, Y0 + H),  # expansion (6.2 x 26.5), bottom edge
    "J11": (X0 + 80, Y0 + H - 10, X0 + W - 9, Y0 + H),
}
# net classes and what is routed first, by the names in build.py: KiCad's own depend on how the sheets are drawn
POWER = ["VIN_RAW", "VIN_PROT", "+12V", "SW5", "+5V", "SW_MOT", "MOT_SUPPLY", "+7.5V", "VBUS",
         "MOT_A_P", "MOT_A_N", "MOT_B_P", "MOT_B_N"]
RAILS_3V3 = ["+3V3", "+3.3VA"]
USB = ["USB_DP_CONN", "USB_DM_CONN", "USB_DP_ESD", "USB_DM_ESD", "USB_DP_MCU", "USB_DM_MCU"]
CRYSTAL = ["OSC_IN", "OSC_OUT"]
DRIVER = ["DRV_nSLEEP", "DRV_AIN1", "DRV_AIN2", "DRV_BIN1", "DRV_BIN2"]


def files(folder: Path):
    sch = next(p for p in folder.glob("*.kicad_sch") if p.with_suffix(".kicad_pro").exists())
    return sch, sch.with_suffix(".kicad_pcb")


def in_kicad(sch: Path, *lists: list) -> list:
    names, wrong = build.compare(sch)
    if wrong:
        raise ValueError("the schematic is not what build.py asks for: " + "; ".join(wrong))
    return [[names[n] for n in some] for some in lists]


def setup(folder: Path) -> dict:
    sch, pcb = files(folder)
    sync = sync_pcb_from_schematic(str(sch))
    stack = set_stackup(str(pcb), copper_layers=4, dielectrics=[  # JLC04161H-7628
        {"index": 1, "thickness_mm": 0.2104, "material": "FR4", "epsilon_r": 4.4, "type": "prepreg"},
        {"index": 2, "thickness_mm": 1.065, "material": "FR4", "epsilon_r": 4.6, "type": "core"},
        {"index": 3, "thickness_mm": 0.2104, "material": "FR4", "epsilon_r": 4.4, "type": "prepreg"}],
        copper_finish="HAL lead-free")
    board.set_board_outline(str(pcb), X0, Y0, W, H, corner_radius_mm=2.0)
    holes = sorted(fp.GetReference() for fp in load(str(pcb)).GetFootprints()
                   if fp.GetReference().startswith("H"))
    corners = [(X0 + HOLE_INSET, Y0 + HOLE_INSET), (X0 + W - HOLE_INSET, Y0 + HOLE_INSET),
               (X0 + HOLE_INSET, Y0 + H - HOLE_INSET), (X0 + W - HOLE_INSET, Y0 + H - HOLE_INSET)]
    for ref, (x, y) in zip(holes, corners):
        board.set_footprint_locked(str(pcb), ref, False)
        board.move_footprint(str(pcb), ref, x, y)
        board.set_footprint_locked(str(pcb), ref, True)
    for ref, (x, y, turned) in FIXED.items():
        board.set_footprint_locked(str(pcb), ref, False)
        board.move_footprint(str(pcb), ref, x, y, rotation_deg=turned)
        board.set_footprint_locked(str(pcb), ref, True)
    # JLC 4-layer limits; 0.2 mm holes for the DRV8833's thermal vias
    rules.set_design_rules(str(pcb), preset="jlcpcb", min_through_hole_mm=0.2)
    # 0.15 mm: the way out between the STM32's pins, 0.5 mm apart
    rules.set_net_class(str(pcb), "Default", track_width_mm=0.15, clearance_mm=0.15,
                        via_diameter_mm=0.5, via_drill_mm=0.3)
    power, rails, usb = in_kicad(sch, POWER, RAILS_3V3, USB)
    # 0.2 mm: the USB-C VBUS/GND pads and the DRV8833's 0.65 mm-pitch outputs are no further apart
    rules.set_net_class(str(pcb), "Power", track_width_mm=0.8, clearance_mm=0.2,
                        via_diameter_mm=0.8, via_drill_mm=0.4, nets=power)
    rules.set_net_class(str(pcb), "Rail3V3", track_width_mm=0.4, clearance_mm=0.2,
                        via_diameter_mm=0.6, via_drill_mm=0.3, nets=rails)
    rules.set_net_class(str(pcb), "USB", track_width_mm=0.25, clearance_mm=0.2, nets=usb)
    # 0.2 mm round a lead's pad: with a via's ring of 0.1 mm the 0.3 mm that JLCPCB keeps between hole and copper there
    leads = {f"{fp.GetReference()}.{p.GetNumber()}" for fp in load(str(pcb)).GetFootprints() for p in fp.Pads()
             if p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH and fp.GetReference() not in ("J2", "U11")}
    pcb_more.edit_pad(str(pcb), sorted(leads), clearance_mm=0.2)
    return {"footprints": len(sync["added"]) + len(sync.get("value_updated", [])), "nets": sync["nets"],
            "missing_footprint": sync["symbols_without_footprint"], "holes": holes,
            "layers": stack.get("copper_layers", stack) if isinstance(stack, dict) else stack}


def sheet_of(pcb: Path) -> dict:
    return {fp.GetReference(): fp.GetSheetname() for fp in load(str(pcb)).GetFootprints()}


def place(folder: Path, effort: float = 1.0, seed: int = 0) -> dict:
    _, pcb = files(folder)
    where = sheet_of(pcb)
    regions, inside = {}, {ref: area for refs, area in NEAR.items() for ref in refs}
    for ref, sheet in where.items():
        if ref.startswith("H") or ref in FIXED:
            continue
        regions[ref] = list(EDGE.get(ref) or inside.get(ref) or AREAS.get(sheet) or (X0 + 1, Y0 + 1, X0 + W - 1, Y0 + H - 1))
    t = time.time()
    r = layout.auto_place(str(pcb), constraints={"regions": regions, "keepouts": [*LABEL_ROOM, MOTOR_ROOM], "hot": ["U2", "U3", "U11", "U4"],
                                                  "hot_spacing_mm": 8},
                          optimize="anneal", seed=seed, effort=effort)
    return {"seconds": round(time.time() - t), "ratsnest_mm": [round(r["ratsnest_before_mm"]),
                                                              round(r["ratsnest_after_mm"])],
            "unplaced": r["unplaced"], "overlaps": r["overlaps_after"],
            "limits_broken": r["principles_report"]["limits_broken"],
            "constraints": {k: v for k, v in (r.get("constraints_report") or {}).items() if k != "distances"}}


def route(folder: Path) -> dict:
    sch, pcb = files(folder)
    routing.add_zone(str(pcb), "GND", layer="In1.Cu", polygon_mm=EDGE_LINE, fill=False)
    routing.add_zone(str(pcb), "GND", layer="B.Cu", polygon_mm=EDGE_LINE, priority=0, fill=False)
    routing.add_zone(str(pcb), "+3V3", layer="In2.Cu", polygon_mm=EDGE_LINE, fill=True)
    for net, name in zip(MOTOR, *in_kicad(sch, list(MOTOR))):
        way = [[X0 + x, Y0 + y] for x, y in MOTOR[net]]
        routing.add_track(str(pcb), way[:3], width_mm=0.4, net=name)
        routing.add_track(str(pcb), way[2:], width_mm=0.8, net=name)
    for way in SENSE:
        routing.add_track(str(pcb), [[X0 + x, Y0 + y] for x, y in way], width_mm=0.4, net="GND")
    t = time.time()
    # what needs room goes first: the crystal (on the top alone), then the wide power and motor
    # copper and the driver's control lines, then USB; everything else fills in after
    first, power, crystal = in_kicad(sch, CRYSTAL + POWER + RAILS_3V3 + DRIVER + USB, POWER, CRYSTAL)
    r = guided_route.route_board(str(pcb), plan={
        "order": first, "global": {"time_budget_s": 600},
        "nets": {**{n: {"layers": ["F.Cu", "B.Cu"]} for n in power},  # an inner track takes half the current
                 **{n: {"layers": ["F.Cu"]} for n in crystal}}})
    out = {k: v for k, v in r.items() if isinstance(v, (int, float, str, bool)) or k == "drc"}
    out["seconds"] = round(time.time() - t)
    out["failed"] = [f"{f.get('net')}: {f.get('from')} -> {f.get('to')}: {str(f.get('reason'))[:90]}"
                     for f in r.get("failed", [])]
    return out


def around(pcb: Path, net: str, margin: float, *only: str) -> list:
    """The rectangle round a net's pads (all of them, or those named: "U2.3"), margin mm wider, kept on the board."""
    boxes = [pad.GetBoundingBox() for fp in load(str(pcb)).GetFootprints() for pad in fp.Pads()
             if pad.GetNetname() == net and (not only or f"{fp.GetReference()}.{pad.GetNumber()}" in only)]
    x0, y0 = min(mm(k.GetLeft()) for k in boxes) - margin, min(mm(k.GetTop()) for k in boxes) - margin
    x1, y1 = max(mm(k.GetRight()) for k in boxes) + margin, max(mm(k.GetBottom()) for k in boxes) + margin
    x0, y0, x1, y1 = max(x0, X0), max(y0, Y0), min(x1, X0 + W), min(y1, Y0 + H)
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def name_pins(pcb: Path) -> None:
    """LABELS on the silkscreen, each beside its pin on the side of the board's middle."""
    pins = {(fp.GetReference(), p.GetNumber()): p.GetPosition() for fp in load(str(pcb)).GetFootprints()
            if fp.GetReference() in LABELS for p in fp.Pads()}
    for (ref, pin), at in pins.items():
        text, (x, y) = LABELS[ref][pin], (mm(at.x), mm(at.y))
        half = len(text) * 0.48 + 0.3                  # a letter is 0.95 mm wide or so at 1 mm high
        if ref == "J5":  # along the bottom edge: read from the side
            board.add_text(str(pcb), text, x, y - 1.5 - half, rotation_deg=90)
        else:
            board.add_text(str(pcb), text, X0 + 14 + half if ref == "J1" else x - 1.6 - half, y)


def finish(folder: Path) -> dict:
    sch, pcb = files(folder)
    # the motor's 1.3 A gets all the copper there is beside its tracks, and the regulators' tabs some to cool on
    (supply, motor), = in_kicad(sch, ["MOT_SUPPLY", "+7.5V"])
    pours = [(supply, around(pcb, supply, 1, "L2.2", "C7.1", "C8.1")), (motor, around(pcb, motor, 1)),
             *(("GND", around(pcb, "GND", 2.5, f"{u}.3")) for u in ("U2", "U3"))]
    for priority, (net, edge) in enumerate(pours, 1):  # where two overlap, the later one has the copper
        routing.add_zone(str(pcb), net, layer="F.Cu", polygon_mm=edge, priority=priority, fill=False)
    pcb_more.edit_zone(str(pcb), layer="F.Cu", all_matching=True, pad_connection="solid")
    name_pins(pcb)      # before the vias, which keep off the letters
    pcb_extra.add_stitching_vias(str(pcb), "GND", pitch_mm=8, margin_mm=2)
    routing.fill_zones(str(pcb))
    silk = layout.tidy_silkscreen(str(pcb))
    pcb_more.move_footprint_text(str(pcb), "J5", x_mm=X0 + 41, y_mm=Y0 + H - 2.5)  # not on its pins' names
    return {"silkscreen": {k: len(v) if isinstance(v, (list, dict)) else v for k, v in silk.items()},
            "fab": fab.fab_package(str(pcb), fab="jlcpcb", assembly=True)}


STAGES = {"setup": setup, "place": place, "route": route, "finish": finish}

if __name__ == "__main__":
    for name in sys.argv[1:] or list(STAGES):
        out = STAGES[name](build.OUT)
        text = json.dumps(out, indent=1, default=str)
        print(name, text if len(text) < 6000 else text[:3000] + "\n...\n" + text[-3000:], flush=True)
