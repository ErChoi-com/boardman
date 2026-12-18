"""Every tool survives whatever a client sends.

Pattern from ErChoi-com/DiscordBot tests/test_ats_scrapers_never_crash.py: state the rule once for
all of them instead of one regression test per crash. For every tool the server lists, arguments
generated from its own input schema -- wrong types, nulls, empty and huge strings, paths that don't
exist, negative and absurd numbers, missing required fields -- must give back a result or a clean
tool error within the time limit, and the server must still answer afterwards.

The server runs with a fresh temp directory as its working directory, so a junk relative path can
only ever land there. Tools that launch programs or need a running KiCad are skipped.

  python tests/tools_never_crash_test.py [--seed N] [--rounds N] [tool ...]
"""
import argparse
import asyncio
import random
import sys
import tempfile
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")

SKIP = {"open_in_kicad", "run_firmware", "bench_open", "bench", "bench_close"}  # launch the KiCad GUI / Renode
SKIP_PREFIX = ("live_",)                          # need an open KiCad (they'd only time out)
SLOW = {"route_board": 120, "repair_routing": 120, "route_analyze": 60, "auto_place": 60, "fill_zones": 60,
        "run_drc": 60, "render_3d": 60, "export_3d": 60, "pcb_apply": 60, "sch_apply": 60}
LIMIT_S = 30

HOSTILE = ["", " ", "null", "None", "0", "-1", "x" * 300, "é🙂", "../../../etc/passwd", "C:\\nope\\x.kicad_pcb",
           "R1.", ".1", "R1.999", "Device:", ":R", "nope:nope", None, True, False, 0, -1, 3.5, 1e15, float("nan"),
           [], {}, [None], {"": None}, [[1]], [[1, 2, 3]]]


def plausible(rng, name: str, schema: dict, files: dict):
    """A value of the kind this argument holds, sometimes pointing at a real (scratch) file."""
    t = schema.get("type") or next((s.get("type") for s in schema.get("anyOf", []) if s.get("type") != "null"), None)
    n = name.lower()
    if "board_path" in n or n == "path":
        return rng.choice([files["pcb"], files["pcb"] + "x", "missing.kicad_pcb"])
    if "schematic_path" in n:
        return rng.choice([files["sch"], "missing.kicad_sch"])
    if n in ("directory",):
        return rng.choice(["proj_a", "proj_b"])
    if n in ("ref", "anchor"):
        return rng.choice(["R1", "U1", "J9", "R"])
    if "pad" in n or "pin" in n:
        return rng.choice(["R1.1", "R1.2", "U1.99", "J1.1"])
    if t == "number":
        return rng.choice([0, 1.27, -50, 100.0, 1e6])
    if t == "integer":
        return rng.choice([0, 1, 2, 4, -3, 10 ** 6])
    if t == "boolean":
        return rng.choice([True, False])
    if t == "array":
        return rng.choice([[], ["R1", "C1"], [[100, 100], [110, 100]], [{"op": "move", "ref": "R1", "x_mm": 1, "y_mm": 1}]])
    if t == "object":
        return rng.choice([{}, {"order": ["*"]}, {"x": 1}])
    return rng.choice(["GND", "R1", "F.Cu", "top", "gerbers", "Device:R", "jlcpcb", "x"])


def gen_args(rng, tool, files):
    props = (tool.inputSchema or {}).get("properties", {})
    req = set((tool.inputSchema or {}).get("required", []))
    args = {}
    for name, sch in props.items():
        roll = rng.random()
        if name in req and roll < 0.08:
            continue                                   # missing required argument
        if name not in req and roll < 0.5:
            continue
        args[name] = rng.choice(HOSTILE) if rng.random() < 0.35 else plausible(rng, name, sch, files)
    return args


async def main(seed: int, rounds: int, only: list[str]):
    work = Path(tempfile.mkdtemp(prefix="kicad_fuzz_"))
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")], cwd=str(work))
    failures, calls, t0 = [], 0, time.perf_counter()
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        proj = await s.call_tool("create_project", {"directory": str(work / "base"), "name": "base"})
        assert not proj.isError, proj
        files = {"pcb": str(work / "base" / "base.kicad_pcb"), "sch": str(work / "base" / "base.kicad_sch")}
        await s.call_tool("sch_apply", {"schematic_path": files["sch"], "verify": False, "ops": [
            {"op": "place", "lib_id": "Device:R", "at": [100, 50], "footprint": "Resistor_SMD:R_0805_2012Metric"},
            {"op": "place", "lib_id": "Device:R", "at": [120, 50], "footprint": "Resistor_SMD:R_0805_2012Metric"},
            {"op": "wire", "from": "R1.2", "to": "R2.1"}]})
        await s.call_tool("set_board_outline", {"board_path": files["pcb"], "x_mm": 100, "y_mm": 100,
                                                "width_mm": 30, "height_mm": 20})
        await s.call_tool("sync_pcb_from_schematic", {"schematic_path": files["sch"]})
        tools = [t for t in (await s.list_tools()).tools
                 if t.name not in SKIP and not t.name.startswith(SKIP_PREFIX) and (not only or t.name in only)]
        rng = random.Random(seed)
        for tool in tools:
            for i in range(rounds):
                args = gen_args(rng, tool, files)
                limit = SLOW.get(tool.name, LIMIT_S)
                calls += 1
                try:
                    res = await asyncio.wait_for(s.call_tool(tool.name, args), timeout=limit)
                    if res.isError:
                        text = " ".join(getattr(c, "text", "") for c in res.content)
                        if not text.strip():
                            failures.append((tool.name, args, "error with no message"))
                except asyncio.TimeoutError:
                    failures.append((tool.name, args, f"no answer in {limit}s"))
                    break
                except Exception as e:  # transport-level: the server died or sent garbage
                    failures.append((tool.name, args, f"transport: {type(e).__name__}: {e}"))
                    break
            try:
                await asyncio.wait_for(s.list_tools(), timeout=10)
            except Exception as e:
                failures.append((tool.name, None, f"server stopped answering after this tool: {e}"))
                break
            print(f"  {tool.name:28s} {rounds} calls ok" if not any(f[0] == tool.name for f in failures)
                  else f"  {tool.name:28s} FAIL")
        stray = [p for p in Path(ROOT).iterdir() if p.name in ("proj_a", "proj_b", "missing.kicad_pcb")]
        if stray:
            failures.append(("<cwd>", None, f"files written outside the work dir: {stray}"))
    dt = time.perf_counter() - t0
    print(f"\n{calls} calls over {len(tools)} tools in {dt:.0f}s, seed {seed}, work dir {work}")
    for name, args, why in failures:
        print(f"  FAIL {name}: {why}\n       args={args!r}"[:600])
    print("\nRESULT:", "PASS" if not failures else f"{len(failures)} FAILURES")
    return not failures


def test_tools_never_crash():  # pytest entry point
    assert asyncio.run(main(seed=1, rounds=3, only=[]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("tools", nargs="*")
    a = ap.parse_args()
    sys.exit(0 if asyncio.run(main(a.seed, a.rounds, a.tools)) else 1)
