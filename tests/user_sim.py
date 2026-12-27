"""Simulated users: build three different boards end to end through the MCP server, the way an
assistant would (search parts, sch_apply, sync, place, route, pour, DRC, fab export), and log every
step that fails or needs a workaround.

  python tests/user_sim.py [blinker|usbc|sensor ...]
"""
import asyncio
import json
import sys
import tempfile
import time
import traceback
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from plain_answer import plain

ROOT = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")

R0805, C0805 = "Resistor_SMD:R_0805_2012Metric", "Capacitor_SMD:C_0805_2012Metric"

BOARDS = {
    # 9 V battery 555 astable LED blinker, all through-hole
    "blinker": dict(
        size=(40, 30), layers=2, rules="jlcpcb",
        ops=[
            {"op": "place", "lib_id": "Timer:NE555P", "at": [101.6, 76.2], "as": "u",
             "footprint": "Package_DIP:DIP-8_W7.62mm"},
            {"op": "place", "lib_id": "Device:R", "at": [76.2, 63.5], "value": "1k", "as": "ra",
             "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal"},
            {"op": "place", "lib_id": "Device:R", "at": [76.2, 88.9], "value": "10k", "as": "rb",
             "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal"},
            {"op": "place", "lib_id": "Device:C_Polarized", "at": [63.5, 101.6], "value": "10u", "as": "ct",
             "footprint": "Capacitor_THT:CP_Radial_D5.0mm_P2.00mm"},
            {"op": "place", "lib_id": "Device:C", "at": [88.9, 114.3], "value": "10n", "as": "cv",
             "footprint": "Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm"},
            {"op": "place", "lib_id": "Device:R", "at": [127, 76.2], "value": "470", "rotation_deg": 90, "as": "rl",
             "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal"},
            {"op": "place", "lib_id": "Device:LED", "at": [152.4, 76.2], "as": "d", "footprint": "LED_THT:LED_D5.0mm"},
            {"op": "place", "lib_id": "Connector:Conn_01x02_Pin", "at": [38.1, 76.2], "value": "9V", "as": "j",
             "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"},
            {"op": "connect", "pins": ["$u.8", "$u.4", "$ra.1", "$j.1"], "net": "+9V"},
            {"op": "connect", "pins": ["$u.1", "$ct.2", "$cv.2", "$d.1", "$j.2"], "net": "GND"},
            {"op": "connect", "pins": ["$ra.2", "$rb.1", "$u.7"], "net": "DIS"},
            {"op": "connect", "pins": ["$rb.2", "$u.6", "$u.2", "$ct.1"], "net": "TRIG"},
            {"op": "connect", "pins": ["$u.5", "$cv.1"], "net": "CV"},
            {"op": "connect", "pins": ["$u.3", "$rl.1"], "net": "OUT"},
            {"op": "wire", "from": "$rl.2", "to": "$d.2"},
            {"op": "power_flag", "pin": "$j.1"},
            {"op": "power_flag", "pin": "$j.2"},
        ]),
    # USB-C 5 V in -> AMS1117 3.3 V out breakout with power LED
    "usbc": dict(
        size=(30, 25), layers=2, rules="jlcpcb", waive=["drc"],
        ops=[
            {"op": "place", "lib_id": "Connector:USB_C_Receptacle_USB2.0_16P", "at": [50.8, 76.2], "as": "j",
             "footprint": "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"},
            {"op": "place", "lib_id": "Regulator_Linear:AMS1117-3.3", "at": [114.3, 63.5], "as": "u",
             "footprint": "Package_TO_SOT_SMD:SOT-223-3_TabPin2"},
            {"op": "place", "lib_id": "Device:C", "at": [96.5, 76.2], "value": "10u", "as": "ci", "footprint": C0805},
            {"op": "place", "lib_id": "Device:C", "at": [132.1, 76.2], "value": "22u", "as": "co", "footprint": C0805},
            {"op": "place", "lib_id": "Device:R", "at": [78.7, 96.5], "value": "5.1k", "as": "rc1", "footprint": R0805},
            {"op": "place", "lib_id": "Device:R", "at": [86.4, 96.5], "value": "5.1k", "as": "rc2", "footprint": R0805},
            {"op": "place", "lib_id": "Device:R", "at": [147.3, 63.5], "value": "1k", "as": "rl", "footprint": R0805},
            {"op": "place", "lib_id": "Device:LED", "at": [147.3, 83.8], "rotation_deg": 90, "as": "d",
             "footprint": "LED_SMD:LED_0805_2012Metric"},
            {"op": "place", "lib_id": "Connector:Conn_01x03_Pin", "at": [170.2, 76.2], "value": "OUT", "as": "jo",
             "mirror": "y", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"},
            {"op": "connect", "pins": ["$j.A4", "$j.A9", "$j.B4", "$j.B9", "$u.3", "$ci.1", "$jo.1"], "net": "VBUS"},
            {"op": "connect", "pins": ["$j.A1", "$j.A12", "$j.B1", "$j.B12", "$j.SH", "$u.1", "$ci.2", "$co.2", "$rc1.2", "$rc2.2", "$d.1",
                                       "$jo.3"], "net": "GND"},
            {"op": "connect", "pins": ["$u.2", "$co.1", "$rl.1", "$jo.2"], "net": "+3V3"},
            {"op": "connect", "pins": ["$j.A5", "$rc1.1"], "net": "CC1"},
            {"op": "connect", "pins": ["$j.B5", "$rc2.1"], "net": "CC2"},
            {"op": "wire", "from": "$rl.2", "to": "$d.2"},
            {"op": "no_connect", "pin": "$j.A6"}, {"op": "no_connect", "pin": "$j.A7"},
            {"op": "no_connect", "pin": "$j.B6"}, {"op": "no_connect", "pin": "$j.B7"},
            {"op": "no_connect", "pin": "$j.A8"}, {"op": "no_connect", "pin": "$j.B8"},
            {"op": "power_flag", "pin": "$j.A4"},
            {"op": "power_flag", "pin": "$j.A1"},
            {"op": "set_field", "ref": "$u", "field": "LCSC", "value": "C6186"},
            {"op": "set_field", "ref": "$ci", "field": "LCSC", "value": "C15850"},
            {"op": "set_field", "ref": "$co", "field": "LCSC", "value": "C45783"},
            {"op": "set_field", "ref": "$rc1", "field": "LCSC", "value": "C27834"},
            {"op": "set_field", "ref": "$rc2", "field": "LCSC", "value": "C27834"},
        ]),
    # BME280 I2C sensor breakout on 4 layers with inner GND plane
    "sensor": dict(
        size=(20, 15), layers=4, rules="jlcpcb",
        ops=[
            {"op": "place", "lib_id": "Sensor:BME280", "at": [101.6, 76.2], "as": "u",
             "footprint": "Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm_ClockwisePinNumbering"},
            {"op": "place", "lib_id": "Device:C", "at": [76.2, 63.5], "value": "100n", "as": "c1", "footprint": C0805},
            {"op": "place", "lib_id": "Device:C", "at": [76.2, 88.9], "value": "100n", "as": "c2", "footprint": C0805},
            {"op": "place", "lib_id": "Device:R", "at": [127, 63.5], "value": "4k7", "as": "r1", "footprint": R0805},
            {"op": "place", "lib_id": "Device:R", "at": [134.6, 63.5], "value": "4k7", "as": "r2", "footprint": R0805},
            {"op": "place", "lib_id": "Connector:Conn_01x04_Pin", "at": [160, 76.2], "value": "I2C", "as": "j",
             "mirror": "y", "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"},
            {"op": "connect", "pins": ["$u.8", "$u.6", "$u.2", "$c1.1", "$c2.1", "$r1.1", "$r2.1", "$j.1"],
             "net": "+3V3"},
            {"op": "connect", "pins": ["$u.1", "$u.7", "$u.5", "$c1.2", "$c2.2", "$j.2"], "net": "GND"},
            {"op": "connect", "pins": ["$u.4", "$r1.2", "$j.3"], "net": "SCL"},
            {"op": "connect", "pins": ["$u.3", "$r2.2", "$j.4"], "net": "SDA"},
            {"op": "power_flag", "pin": "$j.1"},
            {"op": "power_flag", "pin": "$j.2"},
        ]),
}


class Sim:
    def __init__(self, s, name):
        self.s, self.name, self.log, self.issues = s, name, [], []

    async def call(self, tool, **kw):
        t = time.perf_counter()
        res = await self.s.call_tool(tool, kw)
        dt = time.perf_counter() - t
        texts = [c.text for c in res.content if hasattr(c, "text")]
        if res.isError:
            self.log.append((tool, dt, "ERROR"))
            raise RuntimeError(f"{tool}: {' '.join(texts)[:800]}")
        self.log.append((tool, dt, "ok"))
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

    def issue(self, msg):
        print("   !! " + msg)
        self.issues.append(msg)


async def naive_route(sim, pcb, skip=("GND",)):
    """What an assistant does without an autorouter: chain each net's pads nearest-first with
    route_pads, top layer, then check DRC."""
    pads = {}
    for f in await sim.call("list_footprints", board_path=pcb):
        for p in await sim.call("get_pads", board_path=pcb, ref=f["ref"]):
            if p.get("net"):
                pads.setdefault(p["net"], []).append(p)
    n = 0
    for net, ps in pads.items():
        if net in skip or len(ps) < 2:
            continue
        todo, cur = ps[1:], ps[0]
        while todo:
            nxt = min(todo, key=lambda q: (q["x_mm"] - cur["x_mm"]) ** 2 + (q["y_mm"] - cur["y_mm"]) ** 2)
            todo.remove(nxt)
            await sim.call("route_pads", board_path=pcb, from_pad=cur["pad"], to_pad=nxt["pad"])
            n += 1
            cur = nxt
    return n


async def run_board(s, name, spec, work):
    sim = Sim(s, name)
    print(f"\n=== {name} ===")
    try:
        proj = await sim.call("create_project", directory=str(work / name), name=name)
        sch, pcb = proj["schematic"], proj["board"]
        res = await sim.call("sch_apply", schematic_path=sch, ops=spec["ops"])
        print("   ERC:", res["erc_violations"], [d["description"] for d in res["erc_details"]][:5])
        if res["erc_violations"]:
            sim.issue(f"ERC {res['erc_violations']}: {[d['description'] for d in res['erc_details']][:5]}")
        w, h = spec["size"]
        if spec["layers"] != 2:
            await sim.call("set_copper_layers", board_path=pcb, count=spec["layers"])
        await sim.call("set_board_outline", board_path=pcb, x_mm=100, y_mm=100, width_mm=w, height_mm=h)
        await sim.call("set_design_rules", board_path=pcb, preset=spec["rules"])
        await sim.call("sync_pcb_from_schematic", schematic_path=sch)
        ap = await sim.call("auto_place", board_path=pcb)
        print("   place: ratsnest", ap["ratsnest_before_mm"], "->", ap["ratsnest_after_mm"],
              "unplaced", ap["unplaced"], "overlaps", ap["overlaps_after"])
        if ap["unplaced"] or ap["overlaps_after"]:
            sim.issue(f"auto_place left unplaced={ap['unplaced']} overlaps={ap['overlaps_after']}")
            fit = await sim.call("fit_board_outline", board_path=pcb, margin_mm=1.0)
            print("   grew outline:", fit)
        # pours first (inner planes / bottom GND), then route; the router connects what the pour misses
        if spec["layers"] == 4:
            await sim.call("add_zone", board_path=pcb, net="GND", layer="In1.Cu")
            await sim.call("add_zone", board_path=pcb, net="+3V3", layer="In2.Cu")
        else:
            await sim.call("add_zone", board_path=pcb, net="GND", layer="B.Cu")
            if name == "usbc":  # top GND pour too, so the stitching vias have two layers to tie
                await sim.call("add_zone", board_path=pcb, net="GND", layer="F.Cu", priority=0)
        try:
            ar = await sim.call("route_board", board_path=pcb)
            print("   route_board:", f"{ar.get('routed')}/{ar.get('total')}",
                  "failed", [(f.get("net"), f.get("reason")) for f in ar.get("failed", [])][:6],
                  "drc", {k: ar.get("drc", {}).get(k) for k in ("errors", "unconnected")}, f"{ar.get('seconds')}s")
        except Exception as e:
            sim.issue(f"route_board failed: {str(e)[:300]}")
            n = await naive_route(sim, pcb)
            print(f"   manual route: {n} route_pads calls")
        st = await sim.call("add_stitching_vias", board_path=pcb, net="GND", pitch_mm=6)
        vr = await sim.call("via_report", board_path=pcb)
        print("   stitching:", st["vias_added"], "vias; via report total", vr["total"], "unconnected", len(vr["unconnected"]))
        await sim.call("tidy_silkscreen", board_path=pcb)
        drc = await sim.call("run_drc", board_path=pcb, refill_zones=True, max_items=40)
        kinds = {}
        for d in drc["details"]:
            kinds[d["type"]] = kinds.get(d["type"], 0) + 1
        print("   DRC:", drc["violations"], kinds, "| unconnected", drc["unconnected"])
        errs = {}
        for d in drc["details"]:
            if d.get("severity") == "error":
                errs[d["type"]] = errs.get(d["type"], 0) + 1
        if errs or drc["unconnected"]:
            sim.issue(f"DRC errors {errs}, unconnected {drc['unconnected']}")
        fab = await sim.call("fab_package", board_path=pcb, waive=spec.get("waive", []))
        if not fab["ok"]:
            sim.issue(f"fab_package blocked: {[b['why'] for b in fab['blocked_by']]}")
        else:
            print(f"   fab: {Path(fab['zip']).name} ({len(fab['gerber_files'])} files), BOM {fab['bom_lines']} lines, "
                  f"CPL {fab['placed_parts']} parts, rotated {[c['ref'] for c in fab['rotation_corrections']]}, "
                  f"no LCSC: {fab.get('parts_without_part_number', [])}")
        try:
            await sim.call("export_3d", board_path=pcb, format="step")
        except Exception as e:
            sim.issue(f"export_3d step: {str(e)[:150]}")
        await sim.call("render_3d", board_path=pcb, output=str(work / name / f"{name}.png"))
    except Exception as e:
        sim.issue(f"FLOW STOPPED: {e}")
        traceback.print_exc()
    total = sum(t for _, t, _ in sim.log)
    print(f"   {len(sim.log)} tool calls, {total:.1f}s")
    return sim


async def main(names):
    work = Path(tempfile.mkdtemp(prefix="kicad_usersim_"))
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")])
    sims = []
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        for n in names:
            sims.append(await run_board(s, n, BOARDS[n], work))
    print("\n================ SUMMARY", work)
    for sim in sims:
        print(f"{sim.name}: {len(sim.issues)} issues")
        for i in sim.issues:
            print("   -", i)


asyncio.run(main(sys.argv[1:] or list(BOARDS)))
