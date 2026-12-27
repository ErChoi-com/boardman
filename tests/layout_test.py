"""Layout: auto_place on an ATtiny85 board, layout_report, place_near, fit_board_outline, then
autoroute-free routing check via DRC-able result (no overlaps, inside outline)."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from plain_answer import plain

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")
FAIL = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


async def main():
    work = Path(tempfile.mkdtemp(prefix="kicad_layout_"))
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()

        async def call(tool, **kw):
            res = await s.call_tool(tool, kw)
            texts = [c.text for c in res.content if hasattr(c, "text")]
            if res.isError:
                raise RuntimeError(f"{tool} failed: {' '.join(texts)}")
            sc = res.structuredContent
            if sc is not None:
                val = sc["result"] if set(sc) == {"result"} else sc
                if not isinstance(val, str):
                    return val
            try:
                parsed = [plain(json.loads(t)) for t in texts]
                return parsed[0] if len(parsed) == 1 else parsed
            except json.JSONDecodeError:
                return "\n".join(texts)

        proj = await call("create_project", directory=str(work), name="tiny")
        sch, pcb = proj["schematic"], proj["board"]
        R = "Resistor_SMD:R_0805_2012Metric"
        C = "Capacitor_SMD:C_0805_2012Metric"
        res = await call("sch_apply", schematic_path=sch, ops=[
            {"op": "place", "lib_id": "MCU_Microchip_ATtiny:ATtiny85-20S", "at": [101.6, 76.2], "as": "u",
             "footprint": "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm"},
            {"op": "place", "lib_id": "Device:C", "at": [63.5, 76.2], "value": "100n", "footprint": C, "as": "c"},
            {"op": "place", "lib_id": "Device:R", "at": [63.5, 50.8], "value": "10k", "footprint": R, "as": "rp"},
            {"op": "place", "lib_id": "Device:R", "at": [139.7, 63.5], "value": "330", "footprint": R,
             "rotation_deg": 90, "as": "rl"},
            {"op": "place", "lib_id": "Device:LED", "at": [165.1, 63.5], "footprint": "LED_SMD:LED_0805_2012Metric",
             "as": "d"},
            {"op": "place", "lib_id": "Connector:Conn_01x04_Pin", "at": [139.7, 101.6], "value": "ISP",
             "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", "mirror": "y", "as": "j"},
            {"op": "connect", "pins": ["$u.8", "$c.1", "$rp.1", "$j.1"], "net": "+5V"},
            {"op": "connect", "pins": ["$u.4", "$c.2", "$j.2", "$d.1"], "net": "GND"},
            {"op": "connect", "pins": ["$u.1", "$rp.2"], "net": "RESET"},
            {"op": "connect", "pins": ["$u.5", "$rl.1"], "net": "LED"},
            {"op": "wire", "from": "$rl.2", "to": "$d.2"},
            {"op": "connect", "pins": ["$u.6", "$j.3"], "net": "PB1"},
            {"op": "connect", "pins": ["$u.7", "$j.4"], "net": "PB2"},
            {"op": "no_connect", "pin": "$u.2"},
            {"op": "no_connect", "pin": "$u.3"},
            {"op": "power_flag", "pin": "$j.1"},
            {"op": "power_flag", "pin": "$j.2"},
        ])
        print("   erc:", res["erc_violations"], [d["description"] for d in res["erc_details"]])
        check(res["erc_violations"] == 0, "schematic ERC clean")

        await call("set_board_outline", board_path=pcb, x_mm=100, y_mm=100, width_mm=30, height_mm=22)
        await call("add_mounting_holes", board_path=pcb, positions_mm=[[104.5, 104.5], [125.5, 117.5]])
        await call("sync_pcb_from_schematic", schematic_path=sch)
        before = await call("layout_report", board_path=pcb)
        print("   before:", before)
        check(len(before["outside_outline"]) == 6, "synced parts start outside the board")

        ap = await call("auto_place", board_path=pcb)
        print("   roles:", ap["roles"])
        print("   ratsnest:", ap["ratsnest_before_mm"], "->", ap["ratsnest_after_mm"], "| unplaced", ap["unplaced"],
              "| skipped", ap["skipped"])
        check(not ap["unplaced"], "every part placed")
        check(ap["overlaps_after"] == [], f"no overlaps: {ap['overlaps_after']}")
        rep = await call("layout_report", board_path=pcb)
        print("   after:", rep)
        check(rep["outside_outline"] == [], "all parts inside the outline")
        check(rep["ratsnest_mm"] < before["ratsnest_mm"], "ratsnest shrank")
        pads = {p["pad"]: p for p in await call("get_pads", board_path=pcb, ref="U1")}
        c1 = next(f for f in await call("list_footprints", board_path=pcb) if f["ref"] == "C1")
        dist = ((c1["x_mm"] - pads["U1.8"]["x_mm"]) ** 2 + (c1["y_mm"] - pads["U1.8"]["y_mm"]) ** 2) ** 0.5
        check(dist < 6, f"decoupling cap C1 within 6 mm of U1 VCC pin ({dist:.1f} mm)")

        # place_near + fit
        nr = await call("place_near", board_path=pcb, ref="D1", anchor="R2", side="below", gap_mm=0.3)
        print("   place_near:", nr)
        rep2 = await call("layout_report", board_path=pcb)
        check(rep2["overlaps"] == [] or all("D1" not in o for o in rep2["overlaps"]), "place_near made no overlap")
        fit = await call("fit_board_outline", board_path=pcb, margin_mm=1.0, corner_radius_mm=1)
        print("   fit:", fit)
        rep3 = await call("layout_report", board_path=pcb)
        check(rep3["outside_outline"] == [], "fit outline contains every part")

        # still routable & clean geometry: DRC with zone, no routing -> only unconnected items
        await call("add_zone", board_path=pcb, net="GND", layer="B.Cu")
        drc = await call("run_drc", board_path=pcb)
        kinds = sorted({d["type"] for d in drc["details"]})
        print("   drc:", drc["violations"], kinds, "| unconnected", drc["unconnected"])
        check(not {"courtyards_overlap", "copper_edge_clearance"} & set(kinds), "no courtyard/edge DRC errors")
        silk = await call("tidy_silkscreen", board_path=pcb)
        print("   tidy:", silk)
        drc = await call("run_drc", board_path=pcb)
        kinds = sorted({d["type"] for d in drc["details"]})
        print("   drc after tidy:", drc["violations"], kinds)
        check(not any(k.startswith("silk") for k in kinds), "no silkscreen DRC warnings after tidy")
        await call("render_3d", board_path=pcb, output=str(work / "layout.png"))
        print("\nFILES:", work)
    print("\nRESULT:", "PASS" if not FAIL else f"{len(FAIL)} FAILURES: {FAIL}")
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
