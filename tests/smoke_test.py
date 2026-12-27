"""End-to-end smoke test: starts server.py over stdio and exercises the file tools."""
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from plain_answer import plain

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kicad_mcp.app import KICAD_SHARE  # noqa: E402


async def main():
    work = Path(tempfile.mkdtemp(prefix="kicad_mcp_test_"))
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = [t.name for t in (await s.list_tools()).tools]
        print(f"{len(tools)} tools:", ", ".join(tools))

        async def call(_tool, **kw):
            res = await s.call_tool(_tool, kw)
            text = "\n".join(c.text for c in res.content if hasattr(c, "text"))
            if res.isError:
                raise RuntimeError(f"{_tool} failed: {text}")
            print(f"- {_tool}: {text[:300]}")
            sc = res.structuredContent
            if sc is not None:
                val = sc["result"] if set(sc) == {"result"} else sc
                if not isinstance(val, str):
                    return val
            items = [c.text for c in res.content if hasattr(c, "text")]
            try:
                parsed = [plain(json.loads(t)) for t in items]
                val = parsed[0] if len(parsed) == 1 else parsed
                return val["items"] if isinstance(val, dict) and {"items", "cut"} <= set(val) else val     # a long list, cut
            except json.JSONDecodeError:
                return text

        proj = await call("create_project", directory=str(work), name="demo")
        pcb, sch = proj["board"], proj["schematic"]
        await call("search_footprints", query="R_0805_2012Metric", library="Resistor_SMD", limit=3)
        await call("set_board_outline", board_path=pcb, x_mm=100, y_mm=100, width_mm=50, height_mm=30)
        await call("place_footprint", board_path=pcb, footprint="Resistor_SMD:R_0805_2012Metric",
                   ref="R1", value="10k", x_mm=110, y_mm=110)
        await call("place_footprint", board_path=pcb, footprint="Capacitor_SMD:C_0603_1608Metric",
                   ref="C1", value="100n", x_mm=120, y_mm=110)
        await call("place_footprint", board_path=pcb, footprint="LED_SMD:LED_0805_2012Metric",
                   ref="D1", value="RED", x_mm=130, y_mm=110, side="bottom")
        await call("move_footprint", board_path=pcb, ref="R1", x_mm=5, y_mm=2, relative=True, rotation_deg=90)
        await call("rotate_footprint", board_path=pcb, ref="C1", degrees=45)
        await call("set_footprint_side", board_path=pcb, ref="D1", side="top")
        await call("arrange_grid", board_path=pcb, refs=["R1", "C1", "D1"], origin_x_mm=105, origin_y_mm=105,
                   pitch_x_mm=5, pitch_y_mm=5, columns=2)
        await call("list_footprints", board_path=pcb)
        await call("board_info", board_path=pcb)
        await call("delete_footprint", board_path=pcb, ref="D1")
        await call("run_drc", board_path=pcb)
        await call("export_board_plot", board_path=pcb, format="svg")
        await call("list_schematic_symbols", schematic_path=sch)
        await call("run_erc", schematic_path=sch)

        # schematic move on a real demo schematic
        demos = sorted((KICAD_SHARE / "demos").rglob("*.kicad_sch"))
        assert demos, f"no KiCad demo projects in {KICAD_SHARE / 'demos'} (Linux: the kicad-demos package)"
        demo = demos[0]
        sch2 = work / demo.name
        shutil.copy(demo, sch2)
        syms = await call("list_schematic_symbols", schematic_path=str(sch2))
        ref = syms[0]["ref"]
        await call("move_schematic_symbol", schematic_path=str(sch2), ref=ref, x_mm=2.54, y_mm=0, relative=True)
        await call("run_erc", schematic_path=str(sch2))
        print("\nALL OK, files in", work)


asyncio.run(main())

