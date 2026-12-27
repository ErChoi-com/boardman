"""Pin-position correctness under every rotation x mirror, checked against KiCad's own netlist.

For each orientation, place an asymmetric 3-pin connector and label each pin with a unique net
using label_pin (which relies on computed pin positions). If any computed position is off,
KiCad's netlist won't contain that pin on its net.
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


async def main():
    work = Path(tempfile.mkdtemp(prefix="kicad_pins_"))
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
            parsed = [plain(json.loads(t)) for t in texts]
            return parsed[0] if len(parsed) == 1 else parsed

        sch = (await call("create_project", directory=str(work), name="pins"))["schematic"]
        expected = {}
        i = 0
        for mirror in (None, "x", "y"):
            for rot in (0, 90, 180, 270):
                i += 1
                x, y = 30 + (i % 4) * 40, 30 + (i // 4) * 40
                sym = await call("add_symbol", schematic_path=sch, lib_id="Connector:Conn_01x03_Pin",
                                 x_mm=x, y_mm=y, rotation_deg=rot, mirror=mirror)
                for p in sym["pins"]:
                    net = f"N_{sym['ref']}_{p['pin'].split('.')[1]}"
                    await call("label_pin", schematic_path=sch, pin=p["pin"], net=net)
                    expected[net] = p["pin"]
        nl = await call("get_netlist", schematic_path=sch)
        got = {n["name"].lstrip("/"): n["pins"] for n in nl["nets"]}
        bad = {k: (v, got.get(k)) for k, v in expected.items() if got.get(k) != [v]}
        print(f"{len(expected) - len(bad)}/{len(expected)} pins correct")
        for k, (want, have) in bad.items():
            print(f"  FAIL {k}: want {want}, netlist has {have}")
        print("files:", work)
        return 1 if bad else 0


sys.exit(asyncio.run(main()))
