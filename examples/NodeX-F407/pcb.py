"""NodeX-F407 board: the PCB stages after build.py has drawn the schematic.

    python pcb.py <project folder> [stage ...]     stages: setup place route finish (default: all)

setup   sync the schematic onto the board, 4-layer JLC stack, 110 x 85 mm outline with M3 holes in
        the corners, net classes (power, 3V3 rails, USB)
place   every part inside its sheet's area of the floorplan, connectors on their edges
route   GND planes on In1 and B.Cu, +3V3 on In2, then the router: crystal, power and motor nets first
finish  silkscreen tidied clear of pads and parts, DRC, and the JLCPCB order package
Each stage prints what it did as JSON; run them one at a time to look at the board in between."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from kicad_mcp import board, layout, rules, routing, guided_route, fab  # noqa: E402
from kicad_mcp.pcb_models_stackup import set_stackup  # noqa: E402
from kicad_mcp.sync import sync_pcb_from_schematic  # noqa: E402
from kicad_mcp.app import load  # noqa: E402

X0, Y0, W, H = 100.0, 50.0, 110.0, 85.0  # board outline, mm
HOLE_INSET = 4.0

# floorplan: each sheet's parts stay in its area (x0, y0, x1, y1 on the board)
AREAS = {  # courtyard area per sheet: power 1626 mm2, mcu 704, io 460, analog 373, usb_can 330, motor 254
    "/power/":   (X0 + 1, Y0 + 1, X0 + 56, Y0 + 50),
    "/usb_can/": (X0 + 1, Y0 + 50, X0 + 40, Y0 + H - 1),
    "/mcu/":     (X0 + 40, Y0 + 24, X0 + 82, Y0 + 66),
    "/analog/":  (X0 + 56, Y0 + 1, X0 + W - 1, Y0 + 24),
    "/motor/":   (X0 + 82, Y0 + 24, X0 + W - 1, Y0 + 66),
    "/io/":      (X0 + 40, Y0 + 66, X0 + W - 1, Y0 + H - 1),
}
# connectors on their edge (x0, y0, x1, y1), sized from their courtyards, clear of the corner holes
EDGE = {
    "J1": (X0, Y0 + 9, X0 + 17, Y0 + 30),            # 12 V in (13.3 x 13.1), left edge
    "J4": (X0, Y0 + 52, X0 + 14, Y0 + 70),           # USB-C (10.7 x 9.5), left edge
    "J5": (X0 + 12, Y0 + H - 7, X0 + 38, Y0 + H),    # CAN (3.6 x 8.7), bottom edge
    "J8": (X0 + W - 7, Y0 + 26, X0 + W, Y0 + 44),    # motors (3.6 x 11.2), right edge
    "J9": (X0 + W - 7, Y0 + 46, X0 + W, Y0 + 64),    # encoder, right edge
    "J6": (X0 + 58, Y0, X0 + 82, Y0 + 7),            # analog in (3.6 x 16.3), top edge
    "J7": (X0 + 82, Y0, X0 + W - 9, Y0 + 7),         # ADS in, top edge
    "J10": (X0 + 42, Y0 + H - 10, X0 + 76, Y0 + H),  # expansion (6.2 x 26.5), bottom edge
    "J11": (X0 + 76, Y0 + H - 10, X0 + W - 9, Y0 + H),
}
# Nets without a label get their name from KiCad (Net-(J8-Pin_4)), and which nets the schematic
# layout labels can change from one build to the next: such nets are given by one of their pads.
# The DRV8833's charge-pump and VINT capacitors belong right at pins 11 and 14. When the placer turns
# the chip so that those pins face the MCU, the spot beside them lies just outside the motor area, the
# capacitors land 5 mm away and their two connections cannot be routed: they may use the strip between.
PIN_CAPS = {ref: (X0 + 78, Y0 + 24, X0 + W - 1, Y0 + 66) for ref in ("C50", "C51")}
POWER = ["+12V", "+5V", "+9V", "VBUS"]
POWER_PADS = ["J1.1", "J8.1", "J8.2", "J8.3", "J8.4", "D2.1", "D3.1"]   # input, motor outputs, switch nodes
RAILS_3V3 = ["+3V3", "+3.3VA"]
USB_PADS = ["J4.A6", "J4.A7", "R18.2", "R17.2"]                        # D+ and D- at the socket and at the MCU
CRYSTAL_PADS = ["Y1.1", "Y1.3"]


def known(pcb: Path, names: list[str]) -> list[str]:
    """These net names, after checking that the board has each of them: a net class or a routing
    order takes a name the board does not have without a word."""
    have = {p.GetNetname() for fp in load(str(pcb)).GetFootprints() for p in fp.Pads()}
    missing = [n for n in names if n not in have]
    if missing:
        raise ValueError(f"not on the board: {missing}")
    return list(names)


def nets_at(pcb: Path, pads: list[str]) -> list[str]:
    """The net on each of these pads, in their order."""
    brd = load(str(pcb))
    out = []
    for pad in pads:
        ref, num = pad.split(".")
        names = {p.GetNetname() for fp in brd.GetFootprints() if fp.GetReference() == ref
                 for p in fp.Pads() if p.GetNumber() == num}
        if len(names) != 1 or not next(iter(names)):
            raise ValueError(f"{pad}: expected one net on this pad, found {sorted(names)}")
        net = next(iter(names))
        if net in out:   # two of these pads on one net: the schematic joins what this script keeps apart
            raise ValueError(f"{pad} is on {net!r}, the net of {pads[out.index(net)]}: expected a net of its own")
        out.append(net)
    return out


def files(folder: Path):
    sch = next(p for p in folder.glob("*.kicad_sch") if p.with_suffix(".kicad_pro").exists())
    return sch, sch.with_suffix(".kicad_pcb")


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
        board.move_footprint(str(pcb), ref, x, y)
        board.set_footprint_locked(str(pcb), ref, True)
    # JLC 4-layer limits; 0.2 mm holes for the DRV8833's thermal vias
    rules.set_design_rules(str(pcb), preset="jlcpcb", min_through_hole_mm=0.2)
    rules.set_net_class(str(pcb), "Default", track_width_mm=0.2, clearance_mm=0.2,
                        via_diameter_mm=0.6, via_drill_mm=0.3)
    # 0.2 mm: the USB-C VBUS/GND pads and the DRV8833's 0.65 mm-pitch outputs are no further apart
    rules.set_net_class(str(pcb), "Power", track_width_mm=0.8, clearance_mm=0.2,
                        via_diameter_mm=0.8, via_drill_mm=0.4, nets=known(pcb, POWER) + nets_at(pcb, POWER_PADS))
    rules.set_net_class(str(pcb), "Rail3V3", track_width_mm=0.4, clearance_mm=0.2,
                        via_diameter_mm=0.6, via_drill_mm=0.3, nets=known(pcb, RAILS_3V3))
    rules.set_net_class(str(pcb), "USB", track_width_mm=0.25, clearance_mm=0.2, nets=nets_at(pcb, USB_PADS))
    return {"footprints": len(sync["added"]) + len(sync.get("value_updated", [])), "nets": sync["nets"],
            "missing_footprint": sync["symbols_without_footprint"], "holes": holes,
            "layers": stack.get("copper_layers", stack) if isinstance(stack, dict) else stack}


def sheet_of(pcb: Path) -> dict:
    return {fp.GetReference(): fp.GetSheetname() for fp in load(str(pcb)).GetFootprints()}


def place(folder: Path, effort: float = 1.0) -> dict:
    _, pcb = files(folder)
    where = sheet_of(pcb)
    regions = {}
    for ref, sheet in where.items():
        if ref.startswith("H"):
            continue
        regions[ref] = list(EDGE.get(ref) or PIN_CAPS.get(ref) or AREAS.get(sheet) or (X0 + 1, Y0 + 1, X0 + W - 1, Y0 + H - 1))
    t = time.time()
    r = layout.auto_place(str(pcb), constraints={"regions": regions, "hot": ["U2", "U3", "U11", "U4"],
                                                  "hot_spacing_mm": 8},
                          optimize="anneal", seed=0, effort=effort)
    return {"seconds": round(time.time() - t), "ratsnest_mm": [round(r["ratsnest_before_mm"]),
                                                              round(r["ratsnest_after_mm"])],
            "unplaced": r["unplaced"], "overlaps": r["overlaps_after"],
            "constraints": {k: v for k, v in (r.get("constraints_report") or {}).items() if k != "distances"}}


def route(folder: Path) -> dict:
    _, pcb = files(folder)
    edge = [[X0, Y0], [X0 + W, Y0], [X0 + W, Y0 + H], [X0, Y0 + H]]
    routing.add_zone(str(pcb), "GND", layer="In1.Cu", polygon_mm=edge, fill=False)
    routing.add_zone(str(pcb), "GND", layer="B.Cu", polygon_mm=edge, priority=0, fill=False)
    routing.add_zone(str(pcb), "+3V3", layer="In2.Cu", polygon_mm=edge, fill=True)
    t = time.time()
    # what needs room goes first: the crystal (short and direct), then the wide power and motor
    # copper and the driver's control lines, then USB; everything else fills in after
    first = (nets_at(pcb, CRYSTAL_PADS) + POWER + nets_at(pcb, POWER_PADS) + RAILS_3V3 +
             ["DRV_nSLEEP", "DRV_AIN1", "DRV_AIN2", "DRV_BIN1", "DRV_BIN2"] + nets_at(pcb, USB_PADS))
    known(pcb, first)
    r = guided_route.route_board(str(pcb), ripup="all", plan={"order": first, "global": {"time_budget_s": 600}})
    out = {k: v for k, v in r.items() if isinstance(v, (int, float, str, bool)) or k == "drc"}
    out["seconds"] = round(time.time() - t)
    out["failed"] = [f"{f.get('net')}: {f.get('from')} -> {f.get('to')}: {str(f.get('reason'))[:90]}"
                     for f in r.get("failed", [])]
    return out


def finish(folder: Path) -> dict:
    _, pcb = files(folder)
    silk = layout.tidy_silkscreen(str(pcb))
    return {"silkscreen": {k: v for k, v in silk.items() if not isinstance(v, list)},
            "fab": fab.fab_package(str(pcb), fab="jlcpcb", assembly=True)}


STAGES = {"setup": setup, "place": place, "route": route, "finish": finish}

if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    for name in sys.argv[2:] or list(STAGES):
        out = STAGES[name](folder)
        text = json.dumps(out, indent=1, default=str)
        print(name, text if len(text) < 6000 else text[:3000] + "\n...\n" + text[-3000:], flush=True)
