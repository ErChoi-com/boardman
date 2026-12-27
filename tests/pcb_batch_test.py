"""pcb_apply (one load/save, rollback), board cache invalidation, run_drc refill, timings."""
import asyncio
import json
import subprocess
import sys
import tempfile
import time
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


EXTERNAL_MOVE = """
import sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
fp = next(f for f in b.GetFootprints() if f.GetReference() == "R1")
fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(121.0), pcbnew.FromMM(110.0)))
pcbnew.SaveBoard(sys.argv[1], b)
"""


async def main():
    work = Path(tempfile.mkdtemp(prefix="kicad_pcbbatch_"))
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()

        async def call(tool, _ok=True, **kw):
            res = await s.call_tool(tool, kw)
            texts = [c.text for c in res.content if hasattr(c, "text")]
            if res.isError:
                if _ok:
                    raise RuntimeError(f"{tool} failed: {' '.join(texts)}")
                return {"error": " ".join(texts)}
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

        proj = await call("create_project", directory=str(work), name="led")
        sch, pcb = proj["schematic"], proj["board"]
        await call("sch_apply", schematic_path=sch, verify=False, ops=[
            {"op": "place", "lib_id": "Connector:Conn_01x02_Pin", "at": [50.8, 50.8],
             "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"},
            {"op": "place", "lib_id": "Device:R", "at": [76.2, 50.8], "value": "330", "rotation_deg": 90,
             "footprint": "Resistor_SMD:R_0805_2012Metric"},
            {"op": "place", "lib_id": "Device:LED", "at": [101.6, 50.8], "footprint": "LED_SMD:LED_0805_2012Metric"},
            {"op": "connect", "pins": ["J1.1", "R1.1"], "net": "VCC"},
            {"op": "wire", "from": "R1.2", "to": "D1.2"},
            {"op": "connect", "pins": ["D1.1", "J1.2"], "net": "GND"}])
        await call("set_board_outline", board_path=pcb, x_mm=100, y_mm=100, width_mm=40, height_mm=25)
        await call("sync_pcb_from_schematic", schematic_path=sch)

        # rollback: a bad op leaves the file byte-identical
        before = Path(pcb).read_bytes()
        bad = await call("pcb_apply", _ok=False, board_path=pcb, ops=[
            {"op": "move", "ref": "J1", "x_mm": 106, "y_mm": 111},
            {"op": "route", "from_pad": "J1.1", "to_pad": "R9.1"}])
        check("op #1" in bad.get("error", "") and "Nothing was saved" in bad["error"], "bad op reported")
        check(Path(pcb).read_bytes() == before, "failed pcb_apply wrote nothing")
        fps = {f["ref"]: f for f in await call("list_footprints", board_path=pcb)}
        check(fps["J1"]["x_mm"] != 106, "cache dropped the half-applied move")

        # the real batch
        res = await call("pcb_apply", board_path=pcb, drc=True, ops=[
            {"op": "rules", "preset": "jlcpcb"},
            {"op": "net_class", "name": "Power", "track_width_mm": 0.5, "nets": ["VCC", "GND"]},
            {"op": "move_footprints", "moves": [
                {"ref": "J1", "x_mm": 106, "y_mm": 111}, {"ref": "R1", "x_mm": 118, "y_mm": 110},
                {"ref": "D1", "x_mm": 130, "y_mm": 110, "rotation_deg": 180}]},
            {"op": "route", "from_pad": "J1.1", "to_pad": "R1.1"},
            {"op": "route", "from_pad": "R1.2", "to_pad": "D1.2"},
            {"op": "get_pads", "ref": "D1"},
            {"op": "via", "x_mm": 133, "y_mm": 114, "net": "GND"},
            {"op": "zone", "net": "GND", "layer": "B.Cu"},
        ])
        cath = next(p for p in res["results"][5] if p["pad"] == "D1.1")
        check(res["saved"] and res["fill"].startswith("Filled 1"), f"saved once, zone filled: {res.get('fill')}")
        await call("add_track", board_path=pcb, net="GND",
                   points_mm=[[cath["x_mm"], cath["y_mm"]], [cath["x_mm"], 114], [133, 114]])
        drc = await call("run_drc", board_path=pcb, refill_zones=True)
        print("   drc:", drc["violations"], "violations,", drc["unconnected"], "unconnected")
        for d in drc["details"][:6] + drc["unconnected_details"][:6]:
            print("     -", d["description"], d["items"])
        errs = [d for d in drc["details"] if d.get("severity") == "error"]
        check(not errs and drc["unconnected"] == 0, "DRC clean after refill_zones (errors; silk warnings listed above)")

        # cache notices a change made by another process
        await call("list_footprints", board_path=pcb)  # warm
        subprocess.run([sys.executable, "-c", EXTERNAL_MOVE, pcb], check=True, capture_output=True)
        fps = {f["ref"]: f for f in await call("list_footprints", board_path=pcb)}
        check(fps["R1"]["x_mm"] == 121.0, f"external edit seen (R1 x={fps['R1']['x_mm']})")

        # timing: 20 separate calls vs one batch
        t = time.perf_counter()
        for i in range(20):
            await call("move_footprint", board_path=pcb, ref="J1", x_mm=106, y_mm=111 + (i % 2) * 0.1)
        single = time.perf_counter() - t
        t = time.perf_counter()
        await call("pcb_apply", board_path=pcb, ops=[
            {"op": "move", "ref": "J1", "x_mm": 106, "y_mm": 111 + (i % 2) * 0.1} for i in range(20)])
        batch = time.perf_counter() - t
        print(f"   20 moves: separate calls {single:.2f}s, one pcb_apply {batch:.2f}s")
        print("\nFILES:", work)
    print("\nRESULT:", "PASS" if not FAIL else f"{len(FAIL)} FAILURES: {FAIL}")
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
