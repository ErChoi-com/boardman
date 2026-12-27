"""End-to-end: schematic -> netlist -> PCB -> routing -> DRC -> render, all over MCP stdio.

Builds a tiny LED circuit: J1 (2-pin header) -> R1 -> D1 -> GND, with VCC on J1.1.
"""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from plain_answer import plain

ROOT = Path(__file__).resolve().parents[1]
FAIL = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


async def main():
    work = Path(tempfile.mkdtemp(prefix="kicad_e2e_"))
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()

        async def call(tool, **kw):
            res = await s.call_tool(tool, kw)
            texts = [c.text for c in res.content if hasattr(c, "text")]
            if res.isError:
                raise RuntimeError(f"{tool} failed: {' '.join(texts)}")
            print(f"- {tool}")
            if any(getattr(c, "type", "") == "image" for c in res.content):
                return [c for c in res.content if getattr(c, "type", "") == "image"][0]
            sc = res.structuredContent
            if sc is not None:
                val = sc["result"] if set(sc) == {"result"} else sc
                if not isinstance(val, str):
                    return val
            try:
                parsed = [plain(json.loads(t)) for t in texts]
                val = parsed[0] if len(parsed) == 1 else parsed
                return val["items"] if isinstance(val, dict) and {"items", "cut"} <= set(val) else val     # a long list, cut
            except json.JSONDecodeError:
                return "\n".join(texts)

        proj = await call("create_project", directory=str(work), name="led")
        sch, pcb = proj["schematic"], proj["board"]

        # --- schematic
        hits = await call("search_symbols", query="resistor", library="Device", limit=5)
        check(any(h["lib_id"] == "Device:R" for h in hits), "search_symbols finds Device:R")
        j1 = await call("add_symbol", schematic_path=sch, lib_id="Connector:Conn_01x02_Pin", x_mm=50.8, y_mm=50.8,
                        value="PWR", footprint="Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical")
        r1 = await call("add_symbol", schematic_path=sch, lib_id="Device:R", x_mm=76.2, y_mm=50.8, value="330",
                        footprint="Resistor_SMD:R_0805_2012Metric", rotation_deg=90)
        d1 = await call("add_symbol", schematic_path=sch, lib_id="Device:LED", x_mm=101.6, y_mm=50.8, value="RED",
                        footprint="LED_SMD:LED_0805_2012Metric")
        check(j1["ref"] == "J1" and r1["ref"] == "R1" and d1["ref"] == "D1", "auto references J1/R1/D1")
        pins = await call("get_symbol_pins", schematic_path=sch, ref="R1")
        ys = {p["y_mm"] for p in pins}
        check(len(pins) == 2 and ys == {50.8}, f"R1 rotated 90 has horizontal pins: {pins}")

        await call("label_pin", schematic_path=sch, pin="J1.1", net="VCC")
        await call("label_pin", schematic_path=sch, pin="R1.1", net="VCC")
        await call("connect_pins", schematic_path=sch, from_pin="R1.2", to_pin="D1.2")
        await call("connect_power", schematic_path=sch, pin="D1.1", power="GND")
        await call("connect_power", schematic_path=sch, pin="J1.2", power="GND")

        net = await call("get_netlist", schematic_path=sch)
        nets = {n["name"].lstrip("/"): sorted(n["pins"]) for n in net["nets"]}
        print("   nets:", nets)
        check(sorted(nets.get("VCC", [])) == ["J1.1", "R1.1"], "VCC = J1.1 + R1.1")
        check(sorted(nets.get("GND", [])) == ["D1.1", "J1.2"], "GND = D1.1 + J1.2")
        check(any(sorted(v) == ["D1.2", "R1.2"] for v in nets.values()), "R1.2 wired to D1.2")
        erc = await call("run_erc", schematic_path=sch)
        print("   erc:", erc["violations"], [d["description"] for d in erc["details"]][:6])

        # --- pcb
        await call("set_board_outline", board_path=pcb, x_mm=100, y_mm=100, width_mm=40, height_mm=25,
                   corner_radius_mm=2)
        sync = await call("sync_pcb_from_schematic", schematic_path=sch)
        check(sorted(sync["added"]) == ["D1", "J1", "R1"], f"sync added footprints: {sync['added']}")
        await call("move_footprints", board_path=pcb, moves=[
            {"ref": "J1", "x_mm": 106, "y_mm": 111}, {"ref": "R1", "x_mm": 118, "y_mm": 110},
            {"ref": "D1", "x_mm": 130, "y_mm": 110, "rotation_deg": 180}])
        await call("align_footprints", board_path=pcb, refs=["R1", "D1"], axis="y", to="first")
        nl = await call("list_nets", board_path=pcb)
        check(any(n["net"].endswith("VCC") and sorted(n["pads"]) == ["J1.1", "R1.1"] for n in nl), "PCB VCC pads")
        await call("route_pads", board_path=pcb, from_pad="J1.1", to_pad="R1.1", width_mm=0.4)
        await call("route_pads", board_path=pcb, from_pad="R1.2", to_pad="D1.2", width_mm=0.3)
        gnd = next(n["net"] for n in nl if n["net"].endswith("GND"))
        await call("add_zone", board_path=pcb, net=gnd, layer="B.Cu")
        await call("add_via", board_path=pcb, x_mm=133, y_mm=114, net=gnd)
        k = next(p for p in await call("get_pads", board_path=pcb, ref="D1") if p["pad"] == "D1.1")
        check(k["x_mm"] > 130, f"D1 rotated 180 puts cathode on the right: {k}")
        await call("add_track", board_path=pcb, points_mm=[[k["x_mm"], k["y_mm"]], [k["x_mm"], 114], [133, 114]],
                   width_mm=0.3, net=gnd)
        check(len(await call("list_tracks", board_path=pcb, net=gnd)) == 3, "GND net has 2 tracks + 1 via")
        await call("add_mounting_holes", board_path=pcb, positions_mm=[[104, 104], [136, 121]])
        await call("add_text", board_path=pcb, text="LED v1", x_mm=125, y_mm=120)
        await call("fill_zones", board_path=pcb)
        info = await call("board_info", board_path=pcb)
        print("   board:", info)
        drc = await call("run_drc", board_path=pcb)
        print("   drc:", drc["violations"], "violations,", drc["unconnected"], "unconnected")
        for d in drc["details"][:8] + drc["unconnected_details"][:8]:
            print("     -", d["description"], d["items"])
        img = await call("render_3d", board_path=pcb, output=str(work / "render.png"), show=True)
        check(getattr(img, "type", "") == "image" and (work / "render.png").exists(), "render_3d show=True returns image")
        svg = await call("export_board_plot", board_path=pcb, format="svg")
        print("   ", svg["files"][0])
        print("\nFILES:", work)
    print("\nRESULT:", "PASS" if not FAIL else f"{len(FAIL)} FAILURES: {FAIL}")
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
