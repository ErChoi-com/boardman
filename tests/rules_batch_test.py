"""sch_apply (batch, rollback, aliases), net classes, design rules, subprocess zone fill, DSN export."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
FAIL = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


async def main():
    work = Path(tempfile.mkdtemp(prefix="kicad_rules_"))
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
            print(f"- {tool}")
            sc = res.structuredContent
            if sc is not None:
                val = sc["result"] if set(sc) == {"result"} else sc
                if not isinstance(val, str):
                    return val
            try:
                parsed = [json.loads(t) for t in texts]
                return parsed[0] if len(parsed) == 1 else parsed
            except json.JSONDecodeError:
                return "\n".join(texts)

        proj = await call("create_project", directory=str(work), name="led")
        sch, pcb = proj["schematic"], proj["board"]
        ops = [
            {"op": "place", "lib_id": "Connector:Conn_01x02_Pin", "at": [50.8, 50.8], "value": "PWR",
             "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "as": "j"},
            {"op": "place", "lib_id": "Device:R", "at": [76.2, 50.8], "value": "330", "rotation_deg": 90,
             "footprint": "Resistor_SMD:R_0805_2012Metric", "as": "r"},
            {"op": "place", "lib_id": "Device:LED", "at": [101.6, 50.8], "value": "RED",
             "footprint": "LED_SMD:LED_0805_2012Metric", "as": "d"},
            {"op": "connect", "pins": ["$j.1", "$r.1"], "net": "VCC"},
            {"op": "wire", "from": "$r.2", "to": "$d.2"},
            {"op": "connect", "pins": ["$d.1", "$j.2"], "net": "GND"},
            {"op": "power_flag", "pin": "$j.1"},
            {"op": "power_flag", "pin": "$j.2"},
        ]

        # dry run leaves the file untouched
        before = Path(sch).read_text(encoding="utf-8")
        dr = await call("sch_apply", schematic_path=sch, ops=ops, dry_run=True)
        check(Path(sch).read_text(encoding="utf-8") == before, "dry_run restores the file")
        check(dr["applied"] == len(ops), "dry_run applied every op")

        # a bad op rolls the whole batch back
        bad = await call("sch_apply", _ok=False, schematic_path=sch,
                         ops=ops[:2] + [{"op": "wire", "from": "R1.9", "to": "D1.1"}])
        check("error" in bad and "op #2" in bad["error"], f"bad op reported: {bad.get('error', '')[:160]}")
        check(Path(sch).read_text(encoding="utf-8") == before, "failed batch rolled back")

        res = await call("sch_apply", schematic_path=sch, ops=ops)
        check(res["aliases"] == {"j": "J1", "r": "R1", "d": "D1"}, f"aliases {res['aliases']}")
        nets = {n["name"].lstrip("/"): sorted(n["pins"]) for n in res["nets"]}
        print("   nets:", nets)
        check(nets.get("VCC") == ["J1.1", "R1.1"], "VCC = J1.1 + R1.1")
        check(nets.get("GND") == ["D1.1", "J1.2"], "GND = D1.1 + J1.2 (via power symbols)")
        check(any(v == ["D1.2", "R1.2"] for v in nets.values()), "R1.2 wired to D1.2")
        print("   erc:", res["erc_violations"], [d["description"] for d in res["erc_details"]])
        check(res["erc_violations"] == 0, "ERC clean with PWR_FLAGs")

        # --- board, rules, classes
        await call("set_board_outline", board_path=pcb, x_mm=100, y_mm=100, width_mm=40, height_mm=25)
        await call("sync_pcb_from_schematic", schematic_path=sch)
        rules = await call("set_design_rules", board_path=pcb, preset="jlcpcb", min_clearance_mm=0.15)
        check(rules["min_clearance_mm"] == 0.15 and rules["min_through_hole_mm"] == 0.3, f"rules {rules}")
        nl = await call("list_nets", board_path=pcb)
        vcc = next(n["net"] for n in nl if n["net"].endswith("VCC"))
        gnd = next(n["net"] for n in nl if n["net"].endswith("GND"))
        nc = await call("set_net_class", board_path=pcb, name="Power", track_width_mm=0.6, clearance_mm=0.25,
                        via_diameter_mm=0.8, via_drill_mm=0.4, nets=[vcc, gnd])
        check(nc["track_width_mm"] == 0.6, "Power class created")
        pro = json.loads(Path(proj["project"]).read_text(encoding="utf-8"))
        check(any(c["name"] == "Power" for c in pro["net_settings"]["classes"]), "class saved in .kicad_pro")
        classes = await call("list_net_classes", board_path=pcb)
        power = next(c for c in classes["classes"] if c["name"] == "Power")
        check(sorted(power["nets"]) == sorted([vcc, gnd]), f"Power nets {power['nets']}")
        gr = await call("get_design_rules", board_path=pcb)
        check(gr["min_clearance_mm"] == 0.15, "rules survive reload")

        await call("move_footprints", board_path=pcb, moves=[
            {"ref": "J1", "x_mm": 106, "y_mm": 111}, {"ref": "R1", "x_mm": 118, "y_mm": 110},
            {"ref": "D1", "x_mm": 130, "y_mm": 110, "rotation_deg": 180}])
        t = await call("route_pads", board_path=pcb, from_pad="J1.1", to_pad="R1.1")
        check(all(x["width_mm"] == 0.6 for x in t), f"route_pads uses class width: {[x['width_mm'] for x in t]}")
        t = await call("route_pads", board_path=pcb, from_pad="R1.2", to_pad="D1.2")
        check(all(x["width_mm"] == 0.2 for x in t), f"signal net uses Default width: {[x['width_mm'] for x in t]}")
        v = await call("add_via", board_path=pcb, x_mm=133, y_mm=114, net=gnd)
        check(v["size_mm"] == 0.8 and v["drill_mm"] == 0.4, f"via from class {v}")
        k = next(p for p in await call("get_pads", board_path=pcb, ref="D1") if p["pad"] == "D1.1")
        await call("add_track", board_path=pcb, points_mm=[[k["x_mm"], k["y_mm"]], [k["x_mm"], 114], [133, 114]],
                   net=gnd)
        z = await call("add_zone", board_path=pcb, net=gnd, layer="B.Cu")
        check(z["filled"], "zone added and filled (subprocess)")
        f = await call("fill_zones", board_path=pcb)
        check(f.startswith("Filled 1"), f"fill_zones: {f}")
        await call("set_custom_rules", board_path=pcb,
                   rules='(rule "pwr_clear" (condition "A.NetClass == \'Power\'") (constraint clearance (min 0.25mm)))')
        drc = await call("run_drc", board_path=pcb)
        print("   drc:", drc["violations"], "violations,", drc["unconnected"], "unconnected")
        for d in drc["details"][:8] + drc["unconnected_details"][:8]:
            print("     -", d["description"], d["items"])
        check(drc["violations"] == 0 and drc["unconnected"] == 0, "DRC clean")

        dsn = await call("export_dsn", board_path=pcb)
        text = Path(dsn).read_text(encoding="utf-8")
        check("(class Power" in text and "(width 600" in text, "DSN carries the Power class at 0.6 mm")
        st = await call("freerouting_status")
        print("   freerouting:", st.get("will_use"), "|", st.get("problem", "")[:100])
        print("\nFILES:", work)
    print("\nRESULT:", "PASS" if not FAIL else f"{len(FAIL)} FAILURES: {FAIL}")
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
