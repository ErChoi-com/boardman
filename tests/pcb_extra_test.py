"""Exercise the pcb_extra tools on a small generated board. Run: .venv/Scripts/python.exe tests/pcb_extra_test.py"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import kicad_mcp  # noqa: F401,E402
from kicad_mcp.pcb import pcb_extra as X  # noqa: E402
from kicad_mcp.pcb.board import place_footprint, set_board_outline  # noqa: E402
from kicad_mcp.checks.cli_tools import run_drc  # noqa: E402
from kicad_mcp.design.project import create_project  # noqa: E402
from kicad_mcp.pcb.routing import add_track, add_zone, assign_net  # noqa: E402

fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


work = Path(tempfile.mkdtemp(prefix="kicad_pcbx_"))
try:
    pcb = create_project(str(work), "x")["board"]
    set_board_outline(pcb, 0, 0, 40, 30)
    place_footprint(pcb, "Resistor_SMD:R_0805_2012Metric", "R1", "10k", 10, 10)
    place_footprint(pcb, "Resistor_SMD:R_0805_2012Metric", "R2", "10k", 20, 10)
    assign_net(pcb, "SIG", ["R1.2", "R2.1"])
    assign_net(pcb, "GND", ["R1.1", "R2.2"])
    add_track(pcb, [[10.95, 10], [19.05, 10]], width_mm=0.25, layer="F.Cu", net="SIG")

    fi = X.footprint_info("Resistor_SMD:R_0805_2012Metric")
    check(len(fi["pads"]) == 2 and fi["pads"][0]["type"] == "smd", f"footprint_info pads {fi['pads'][:1]}")

    hit = X.get_net_at_point(pcb, 15, 10, "F.Cu")
    check(hit["nets"] == ["SIG"], f"net at track midpoint {hit['nets']}")
    check(X.get_net_at_point(pcb, 30, 25)["nets"] == [], "nothing at empty spot")

    reg = X.items_in_region(pcb, 5, 5, 15, 15)
    check([f["ref"] for f in reg["footprints"]] == ["R1"], f"region footprints {[f['ref'] for f in reg['footprints']]}")
    check(reg["tracks_by_net"].get("SIG") == 1, f"region tracks {reg['tracks_by_net']}")

    mt = X.modify_tracks(pcb, net="SIG", width_mm=0.4)
    check(mt["changed"] == 1, f"modify_tracks {mt}")

    ko = X.add_keepout(pcb, rect_mm=[30, 2, 38, 12], name="ANT")
    check(ko["forbids"] == ["tracks", "vias", "copper_pour"], f"keepout {ko}")

    add_zone(pcb, "GND", "F.Cu")
    add_zone(pcb, "GND", "B.Cu")
    zones = X.list_zones(pcb)
    check(sum(z["kind"] == "keepout" for z in zones) == 1 and sum(z["kind"] == "zone" for z in zones) == 2,
          f"list_zones {[(z['kind'], z['net'], z['layers']) for z in zones]}")

    st = X.add_stitching_vias(pcb, "GND", pitch_mm=5)
    check(st["vias_added"] > 5, f"stitching vias {st.get('vias_added')} {st.get('why', '')}")
    ko_hit = X.items_in_region(pcb, 30.5, 2.5, 37.5, 11.5)
    check(not ko_hit["vias_by_net"], f"no vias inside keep-out {ko_hit['vias_by_net']}")
    vr = X.via_report(pcb)
    check(vr["total"] == st["vias_added"] and not vr["unconnected"], f"via_report {vr['total']} unconn {vr['unconnected'][:2]}")

    drc = run_drc(pcb, refill_zones=True, max_items=30)
    bad = [d for d in drc["details"] if d["type"] in ("via_dangling", "clearance", "hole_clearance", "copper_edge_clearance")]
    check(not bad, f"no via DRC problems: {bad[:3]}")

    d = X.duplicate_footprint(pcb, "R1", "R9", dx_mm=0, dy_mm=8)
    check(d["ref"] == "R9", f"duplicate {d}")
    arr = X.place_footprint_array(pcb, "LED_SMD:LED_0805_2012Metric", "D", 1, 2, 3, 5, 20, 4, 4, value="LED")
    check(arr["placed"] == ["D1", "D2", "D3", "D4", "D5", "D6"], f"array {arr['placed']}")
    try:
        X.place_footprint_array(pcb, "LED_SMD:LED_0805_2012Metric", "D", 3, 1, 1, 5, 5, 1, 1)
        check(False, "array refuses existing refs")
    except ValueError:
        check(True, "array refuses existing refs")

    rp = X.replace_footprint(pcb, "R2", "Resistor_SMD:R_0603_1608Metric")
    check(rp["footprint"].endswith("R_0603_1608Metric") and not rp["pads_without_match"], f"replace {rp['footprint']}")
    check("SIG" in X.get_net_at_point(pcb, 20 - 0.775, 10)["nets"], "replaced pad keeps net SIG")

    g = X.group_footprints(pcb, ["D1", "D2"], "leds")
    check(g["members"] == ["D1", "D2"], "group")
    X.set_board_origin(pcb, 0, 30)
    X.set_board_thickness(pcb, 1.0)
    sk = X.get_stackup(pcb)
    check(abs(sk["thickness_mm"] - 1.0) < 1e-6 and sk["copper_layers"] == 2, f"stackup {sk['thickness_mm']}")

    dz = X.delete_zones(pcb, keepouts=True, name="ANT")
    check(dz["deleted"] == 1, f"delete keepout {dz}")
finally:
    shutil.rmtree(work, ignore_errors=True)

print("RESULT:", "PASS" if not fails else f"{len(fails)} FAILURES")
sys.exit(1 if fails else 0)
