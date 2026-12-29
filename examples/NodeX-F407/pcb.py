"""NodeX-F407 board: the PCB stages after build.py has drawn the schematic.

    python pcb.py [stage ...]     stages: setup place route finish (default: all), on NodeX-F407/ beside this file

setup   sync the schematic onto the board, 4-layer JLC stack, 115 x 90 mm outline with M3 holes in
        the corners, net classes (power, 3V3 rails, USB)
place   every part where PLACED has it
route   GND planes on In1 and B.Cu, +3V3 on In2, the tracks of DRAWN, then the router for all the others
finish  ground and motor copper on the front, ground vias, pin names, silkscreen tidied clear of pads and parts, and the
        JLCPCB order package
PLACED came out of boardman's placer: the best of eight layouts, with some parts moved by hand since (the motor driver,
the 5 V converter, the capacitors beside U1). The board saved here was routed with the router of pull request 53, as it stood on
29 December 2026. Another version lays the tracks that aren't in DRAWN another way: check what comes out before you order it.
Each stage prints what it did as JSON; run them one at a time to look at the board in between."""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import build  # noqa: E402
import pcbnew  # noqa: E402  (boardman finds KiCad's)
from kicad_mcp.pcb import board, layout, pcb_extra, pcb_more, rules, routing, guided_route  # noqa: E402
from kicad_mcp.output import fab  # noqa: E402
from kicad_mcp.kicad import cli  # noqa: E402
from kicad_mcp.pcb.pcb_models_stackup import set_stackup  # noqa: E402
from kicad_mcp.design.sync import sync_pcb_from_schematic  # noqa: E402
from kicad_mcp.app import iu, load, mm, save  # noqa: E402

X0, Y0, W, H = 100.0, 50.0, 115.0, 90.0  # board outline, mm
EDGE_LINE = [[X0, Y0], [X0 + W, Y0], [X0 + W, Y0 + H], [X0, Y0 + H]]
HOLE_INSET = 4.0

# where each part stands: mm from the board's corner, and its angle
PLACED = {
    "C1": (7.15, 55.75, 180), "C2": (45.5, 21, 270), "C3": (10.65, 53, 270), "C4": (34.88, 42.1, 0),
    "C5": (34.66, 34.6, 270), "C6": (35, 22.5, 180), "C7": (74, 30, 0), "C8": (75, 18, 0), "C9": (38.95, 34.45, 0),
    "C10": (47.5, 39, 90), "C11": (83, 5.5, 0), "C12": (92.5, 5.5, 0), "C13": (62, 78.35, 180),
    "C14": (62, 75.15, 180), "C15": (67, 82, 0), "C16": (62.6, 65.85, 90), "C17": (82.5, 63.5, 90),
    "C18": (46, 53, 270), "C19": (66, 61, 90), "C20": (61.88, 71.95, 180), "C21": (77, 83, 270),
    "C22": (80.5, 82, 0), "C23": (83.5, 67.5, 0), "C24": (60.3, 66.15, 180), "C25": (57.5, 69, 180),
    "C26": (58.8, 72.2, 180), "C27": (47, 84.5, 270), "C28": (43, 83.5, 180), "C29": (12.5, 72.5, 270),
    "C30": (4.9, 73.6, 90), "C31": (43, 62, 0), "C33": (53, 57, 0), "C34": (49, 64.5, 270), "C35": (70, 42.5, 180),
    "C36": (70.5, 52.5, 0), "C37": (53.5, 67.5, 270), "C38": (62, 76.75, 180), "C39": (72.5, 82, 0),
    "C40": (58.8, 74, 180), "C41": (62, 73.55, 180), "C42": (85, 18.5, 270), "C43": (75.5, 49, 90),
    "C44": (95, 17, 0), "C45": (95, 14, 0), "C46": (89, 13, 0), "C47": (84, 14, 180), "C48": (94, 29.1, 90),
    "C49": (89.5, 37.6, 180), "C50": (90, 41.6, 180), "C51": (95, 33.6, 90), "C52": (83, 74, 0),
    "C53": (83.5, 71, 0), "C54": (89.5, 33.4, 180), "D1": (42.5, 12.5, 90), "D2": (13.4, 54.35, 270),
    "D3": (47.5, 27.5, 180), "D4": (57, 38.5, 180), "D5": (31.5, 79.5, 90), "D7": (30.4, 33.2, 270),
    "D8": (112, 47, 180), "D9": (89.5, 66.5, 0), "D10": (65.5, 55.5, 90), "D11": (86.5, 62.5, 0),
    "D12": (37.5, 64.5, 180), "DZ1": (23.8, 16, 270), "F1": (29.5, 12.5, 0), "F2": (66.5, 33.5, 270),
    "FB1": (87.5, 24.5, 180), "J1": (10.5, 18, 270), "J2": (70.5, 58, 90), "J3": (60, 62, 180),
    "J4": (3.65, 66, 270), "J5": (31, 87.5, 90), "J6": (72, 2.5, 90), "J7": (101.7, 2.5, 270),
    "J8": (112.5, 42, 180), "J9": (112.5, 51.5, 0), "J10": (73.86, 84.95, 270), "J11": (82, 87.5, 90),
    "JP1": (65, 49.5, 90), "JP2": (31, 75.8, 90), "L1": (25.45, 41.8, 0), "L2": (66.5, 17.5, 0),
    "Q1": (20.4, 16.5, 180), "R1": (20.4, 19.5, 180), "R2": (55.5, 26.5, 0), "R3": (60.5, 30.5, 180),
    "R4": (32.5, 33.6, 90), "R5": (107, 48.5, 90), "R6": (54, 72.5, 0), "R7": (71, 62, 0), "R8": (78, 87.5, 270),
    "R9": (53, 75.5, 180), "R10": (46, 78.5, 90), "R11": (47.5, 73.5, 180), "R12": (94.5, 62, 270),
    "R13": (60.5, 48.5, 270), "R14": (91, 61, 90), "R15": (13, 61.5, 0), "R16": (7.5, 75.5, 270),
    "R17": (16.5, 66, 0), "R18": (22.5, 64, 0), "R19": (21.5, 69.5, 0), "R20": (31, 66.5, 90),
    "R21": (2.5, 73.6, 90), "R22": (37, 69.5, 0), "R23": (36, 62.5, 180), "R24": (54.5, 49, 270),
    "R25": (48, 58.5, 270), "R26": (73, 38.5, 180), "R27": (77, 42.5, 270), "R28": (80, 58.5, 270),
    "R29": (43, 58, 0), "R30": (49.5, 69.5, 180), "R31": (64, 40.5, 270), "R32": (59.5, 44, 180),
    "R33": (89, 20, 90), "R34": (92.9, 21.3, 90), "R35": (99.5, 8.5, 270), "R36": (95.5, 10.5, 270),
    "R37": (90.5, 9.5, 180), "R38": (84, 10, 180), "R39": (100.6, 32.4, 180), "R40": (99, 43.6, 270),
    "R41": (106, 54, 270), "R42": (98.5, 62.5, 270), "R43": (89.5, 71, 180), "R44": (95, 67, 180),
    "R45": (57.5, 78, 270), "SW1": (82, 50.5, 90), "SW2": (39, 76.5, 0), "TH1": (85, 58.5, 0),
    "TP1": (36.5, 13.5, 0), "TP2": (100.5, 27.5, 0), "U1": (72.5, 72, 0), "U2": (12.9, 40.5, 90), "U3": (53, 15, 90),
    "U4": (47.5, 46.5, 270), "U5": (51.5, 79.5, 180), "U6": (11.5, 66.5, 0), "U7": (42.5, 67, 270),
    "U8": (53, 62, 270), "U9": (71.5, 47.5, 270), "U10": (89.5, 16, 180), "U11": (96, 38.6, 180),
    "Y1": (61.5, 69.35, 180),
}
# the names of these pins go on the silkscreen
LABELS = {"J1": {"1": "+12V", "2": "GND"}, "J5": {"1": "CANH", "2": "CANL", "3": "GND"},
          "J8": {"1": "A+", "2": "A-", "3": "B-", "4": "B+"}, "J9": {"1": "3V3", "2": "GND", "3": "ENCA", "4": "ENCB"}}
# tracks drawn by hand on the front, before the router: (net, width, way), mm from the board's corner
DRAWN = [
    # the motor outputs, side by side with nothing in their way: 0.4 mm out between U11's pins, then 0.8 mm to J8
    ("MOT_A_P", 0.4, [(98.86, 40.225), (100.2, 40.225), (101.975, 42)]), ("MOT_A_P", 0.8, [(101.975, 42), (112.5, 42)]),
    ("MOT_A_N", 0.4, [(98.86, 38.925), (100.2, 38.925), (100.735, 39.46)]), ("MOT_A_N", 0.8, [(100.735, 39.46), (112.5, 39.46)]),
    ("MOT_B_N", 0.4, [(98.86, 38.275), (100.2, 38.275), (101.555, 36.92)]), ("MOT_B_N", 0.8, [(101.555, 36.92), (112.5, 36.92)]),
    ("MOT_B_P", 0.4, [(98.86, 36.975), (100.2, 36.975), (102.795, 34.38)]), ("MOT_B_P", 0.8, [(102.795, 34.38), (112.5, 34.38)]),
    # AISEN, BISEN and GND to the ground under U11: a motor's current too
    ("GND", 0.4, [(98.86, 39.575), (96, 39.575)]), ("GND", 0.4, [(98.86, 37.625), (96, 37.625)]),
    ("GND", 0.4, [(93.14, 38.925), (96, 38.925)]),
    # the motor supply from its fuse to the clamp D4, the capacitors C54 and C49, and U11
    ("+7.5V", 1.2, [(66.45, 35.6), (66.7, 35.85), (90.97, 35.85), (90.97, 33.4)]),
    ("+7.5V", 1.2, [(66.45, 35.6), (63.6, 38.45), (59.16, 38.45)]),
    ("+7.5V", 0.8, [(90.97, 35.85), (90.97, 37.17), (90.54, 37.6), (90.28, 37.6)]),
    ("+7.5V", 0.4, [(90.97, 37.17), (92.075, 38.275), (93.14, 38.275)]),
    # 12 V to the 5 V converter, round its other side, so that its switching track need not cross it
    ("+12V", 0.8, [(31.6, 12.45), (31.6, 14.9), (30.6, 15.9), (26.6, 15.9), (25.8, 16.7), (25.8, 29.5), (23.8, 31.5),
                   (7.9, 31.5), (5.9, 33.5), (5.9, 46.2), (7, 47.3), (9.5, 47.3)]),
    # the crystal, short and without a via
    ("OSC_IN", 0.15, [(62.6, 68.5), (63.74, 68.5), (63.74, 71.4), (63.84, 71.5), (64.82, 71.5)]),
    ("OSC_IN", 0.15, [(61.08, 66.15), (61.5, 66.57), (61.5, 68), (62, 68.5), (62.6, 68.5)]),
    ("OSC_OUT", 0.15, [(60.4, 70.2), (60.4, 71.13), (63.17, 71.13), (63.44, 71.4), (63.44, 71.75), (63.69, 72), (64.82, 72)]),
    ("OSC_OUT", 0.15, [(58.28, 69), (59.48, 70.2), (60.4, 70.2)]),
]
# copper for the motor's current, on the front round its parts
MOTOR_POUR = [(57.5, 36.8), (62.8, 36.8), (64, 34.4), (89.2, 34.4), (89.2, 26.5), (97, 26.5), (97, 35.4), (92.2, 35.4),
              (92.2, 37.6), (89.2, 38.8), (89.2, 37.3), (67.5, 37.3), (64.2, 40.3), (57.5, 40.3)]
# net classes and what is routed first, by the names in build.py: KiCad's own depend on how the sheets are drawn
POWER = ["VIN_RAW", "VIN_PROT", "+12V", "SW5", "+5V", "SW_MOT", "MOT_SUPPLY", "+7.5V", "VBUS",
         "MOT_A_P", "MOT_A_N", "MOT_B_P", "MOT_B_N"]
RAILS_3V3 = ["+3V3", "+3.3VA"]
USB = ["USB_DP_CONN", "USB_DM_CONN", "USB_DP_ESD", "USB_DM_ESD", "USB_DP_MCU", "USB_DM_MCU"]
FIRST = ["VBUS", "SW_MOT", "SW5", "VIN_RAW", "VIN_PROT", "+12V", "+5V", "MOT_SUPPLY", "+7.5V", "USB_DP_MCU", "USB_DM_MCU",
         "EXP_PE2", "EXP_PE3", "EXP_PE4", "EXP_PE5", "EXP_PE6"]
ON_TOP = ["SW5", "SW_MOT", "MOT_SUPPLY", "USB_DP_CONN", "USB_DM_CONN"]     # what radiates or must be short: no via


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


def place(folder: Path) -> dict:
    _, pcb = files(folder)
    b = load(str(pcb))
    parts = {f.GetReference(): f for f in b.GetFootprints() if not f.GetReference().startswith("H")}
    if set(parts) != set(PLACED):
        raise ValueError(f"not in PLACED, or not on the board: {sorted(set(parts) ^ set(PLACED))}")
    for ref, (x, y, turned) in PLACED.items():
        parts[ref].SetOrientationDegrees(turned)
        parts[ref].SetPosition(pcbnew.VECTOR2I(iu(X0 + x), iu(Y0 + y)))
        parts[ref].SetLocked(ref.startswith("J") and ref[1:].isdigit())      # the plugs stay when anything is placed anew
    save(b, str(pcb))
    return {"placed": len(PLACED), "overlaps": pcb_more.check_courtyard_overlaps(str(pcb))}


def route(folder: Path) -> dict:
    sch, pcb = files(folder)
    routing.add_zone(str(pcb), "GND", layer="In1.Cu", polygon_mm=EDGE_LINE, fill=False)
    routing.add_zone(str(pcb), "GND", layer="B.Cu", polygon_mm=EDGE_LINE, priority=0, fill=False)
    routing.add_zone(str(pcb), "+3V3", layer="In2.Cu", polygon_mm=EDGE_LINE, fill=False)
    first, on_top, drawn = in_kicad(sch, FIRST, ON_TOP, [net for net, _, _ in DRAWN])
    for net, (_, width, way) in zip(drawn, DRAWN):
        routing.add_track(str(pcb), [[X0 + x, Y0 + y] for x, y in way], width_mm=width, net=net)
    t = time.time()
    r = guided_route.route_board(str(pcb), plan={"order": first, "nets": {n: {"layers": ["F.Cu"]} for n in on_top}})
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


def starved(pcb: Path) -> set:
    """The ids of the pads that KiCad's own check finds with too few thermal spokes."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "drc.json"
        cli.output("pcb", "drc", "--format", "json", "--severity-all", "-o", str(out), str(pcb))
        found = json.loads(out.read_text(encoding="utf-8"))["violations"]
    return {i["uuid"] for v in found if v["type"] == "starved_thermal" for i in v["items"]}


def solid(pcb: Path, chosen) -> list:
    """Join the pads that chosen(footprint, pad) picks to their pour all round, without thermal spokes."""
    b, done = load(str(pcb)), []
    for f in b.GetFootprints():
        for p in f.Pads():
            if chosen(f, p):
                p.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_FULL)
                done.append(f"{f.GetReference()}.{p.GetNumber()}")
    save(b, str(pcb))
    return sorted(set(done))


def finish(folder: Path) -> dict:
    sch, pcb = files(folder)
    (supply, motor), = in_kicad(sch, ["MOT_SUPPLY", "+7.5V"])
    routing.add_zone(str(pcb), "GND", layer="F.Cu", polygon_mm=EDGE_LINE, priority=0, fill=False)
    # the motor's 1.3 A gets copper beside its tracks; where two overlap, the later one has it
    for priority, (net, edge) in enumerate([(supply, around(pcb, supply, 0.8, "L2.2", "C7.1", "C8.1", "F2.1")),
                                            (motor, [[X0 + x, Y0 + y] for x, y in MOTOR_POUR])], 1):
        routing.add_zone(str(pcb), net, layer="F.Cu", polygon_mm=edge, priority=priority, fill=False)
        pcb_more.edit_zone(str(pcb), net=net, layer="F.Cu", pad_connection="solid")
    # the converters' and the driver's heat pads: into the ground round them
    joined = solid(pcb, lambda f, p: f.GetReference() in ("U2", "U3", "U11") and p.GetNetname() == "GND"
                   and mm(p.GetSizeX()) * mm(p.GetSizeY()) > 9)
    name_pins(pcb)      # before the vias, which keep off the letters
    pcb_extra.add_stitching_vias(str(pcb), "GND", pitch_mm=8, margin_mm=2)
    routing.fill_zones(str(pcb))
    silk = layout.tidy_silkscreen(str(pcb))
    pcb_more.move_footprint_text(str(pcb), "J5", x_mm=X0 + 41, y_mm=Y0 + H - 2.5)  # not on its pins' names
    pcb_more.move_footprint_text(str(pcb), "D5", x_mm=X0 + 34.5, y_mm=Y0 + 80.65)
    # a ground pad with room for one spoke only is joined all round instead
    for _ in range(3):
        thin = starved(pcb)
        if not thin:
            break
        joined += solid(pcb, lambda f, p: p.m_Uuid.AsString() in thin)
        routing.fill_zones(str(pcb))
    return {"solid": joined, "silkscreen": {k: len(v) if isinstance(v, (list, dict)) else v for k, v in silk.items()},
            "fab": fab.fab_package(str(pcb), fab="jlcpcb", assembly=True)}


STAGES = {"setup": setup, "place": place, "route": route, "finish": finish}

if __name__ == "__main__":
    for name in sys.argv[1:] or list(STAGES):
        out = STAGES[name](build.OUT)
        text = json.dumps(out, indent=1, default=str)
        print(name, text if len(text) < 6000 else text[:3000] + "\n...\n" + text[-3000:], flush=True)
