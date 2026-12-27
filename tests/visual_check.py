"""Visual check: drive server.py over stdio, export the PCB as SVG before/after edits, render PNGs.

Run:  .venv\\Scripts\\python.exe tests\\visual_check.py
Output: tests\\artifacts\\before.png, after.png, compare.png (+ the raw SVGs).
"""
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from plain_answer import plain

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _render import side_by_side, svg_to_png  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "tests" / "artifacts"


async def main():
    ART.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="kicad_mcp_visual_"))
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()

        async def call(_tool, **kw):
            res = await s.call_tool(_tool, kw)
            text = "\n".join(c.text for c in res.content if hasattr(c, "text"))
            if res.isError:
                raise RuntimeError(f"{_tool} failed: {text}")
            print(f"- {_tool}: {text[:200]}")
            sc = res.structuredContent
            if sc is not None:
                val = sc["result"] if set(sc) == {"result"} else sc
                if not isinstance(val, str):
                    return val
            try:
                return plain(json.loads(text))
            except json.JSONDecodeError:
                return text

        async def export_svg(name):
            res = await call("export_board_plot", board_path=pcb, format="svg",
                             options={"fit_page_to_board": True, "exclude_drawing_sheet": True})
            svg = Path(res["files"][0])
            dst = ART / f"{name}.svg"
            shutil.copy(svg, dst)
            return dst

        proj = await call("create_project", directory=str(work), name="visual")
        pcb = proj["board"]
        await call("set_board_outline", board_path=pcb, x_mm=100, y_mm=100, width_mm=50, height_mm=30)
        await call("place_footprint", board_path=pcb, footprint="Resistor_SMD:R_0805_2012Metric",
                   ref="R1", value="10k", x_mm=110, y_mm=110)
        await call("place_footprint", board_path=pcb, footprint="Capacitor_SMD:C_0603_1608Metric",
                   ref="C1", value="100n", x_mm=125, y_mm=110)
        await call("place_footprint", board_path=pcb, footprint="LED_SMD:LED_0805_2012Metric",
                   ref="D1", value="RED", x_mm=140, y_mm=110)
        before_svg = await export_svg("before")

        await call("move_footprint", board_path=pcb, ref="R1", x_mm=10, y_mm=10, relative=True, rotation_deg=90)
        await call("rotate_footprint", board_path=pcb, ref="C1", degrees=45)
        await call("set_footprint_side", board_path=pcb, ref="D1", side="bottom")
        await call("list_footprints", board_path=pcb)
        after_svg = await export_svg("after")

    before = svg_to_png(before_svg, ART / "before.png")
    after = svg_to_png(after_svg, ART / "after.png")
    side_by_side(before, after, ART / "compare.png")
    print("\nWrote", before, after, ART / "compare.png", sep="\n  ")


if __name__ == "__main__":
    asyncio.run(main())
