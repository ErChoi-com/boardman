"""Hierarchical schematic: root with an MCU, a reused 'led' sub-sheet used twice, and a 'power'
sub-sheet with an LDO. Checks ERC, the project-wide netlist, unique references across the two
copies, and sync to the PCB."""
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
R, C = "Resistor_SMD:R_0805_2012Metric", "Capacitor_SMD:C_0805_2012Metric"


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAIL.append(msg)


async def main():
    work = Path(tempfile.mkdtemp(prefix="kicad_hier_"))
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

        proj = await call("create_project", directory=str(work), name="hier")
        root, pcb = proj["schematic"], proj["board"]
        # root: connector + two LED channels (same sheet file twice) + power sheet
        await call("sch_apply", schematic_path=root, verify=False, ops=[
            {"op": "place", "lib_id": "Mechanical:MountingHole", "at": [50.8, 50.8],
             "footprint": "MountingHole:MountingHole_3.2mm_M3"},  # excluded from the BOM: travels to the board
            {"op": "place", "lib_id": "Connector:Conn_01x04_Pin", "at": [50.8, 76.2], "as": "j",
             "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"},
            {"op": "sheet", "name": "Power", "at": [101.6, 50.8], "width_mm": 30.48, "height_mm": 15.24},
            {"op": "sheet", "name": "LED_A", "file": "led.kicad_sch", "at": [101.6, 76.2]},
            {"op": "sheet", "name": "LED_B", "file": "led.kicad_sch", "at": [101.6, 106.68]},
        ])
        sheets = await call("list_sheets", schematic_path=root)
        print("   sheets:", [(n["name"], Path(n["file"]).name, n["depth"]) for n in sheets])
        check(len(sheets) == 4 and sum(Path(n["file"]).name == "led.kicad_sch" for n in sheets) == 2,
              "root + power + led used twice")

        pw, led = str(work / "Power.kicad_sch"), str(work / "led.kicad_sch")
        await call("sch_apply", schematic_path=pw, verify=False, ops=[
            {"op": "place", "lib_id": "Regulator_Linear:AMS1117-3.3", "at": [101.6, 76.2], "as": "u",
             "footprint": "Package_TO_SOT_SMD:SOT-223-3_TabPin2"},
            {"op": "place", "lib_id": "Device:C", "at": [127, 88.9], "value": "10u", "footprint": C, "as": "c"},
            {"op": "power", "pin": "$u.1", "power": "GND"},
            {"op": "power", "pin": "$c.2", "power": "GND"},
            {"op": "wire", "from": "$u.2", "to": "$c.1"},
        ])
        await call("sch_apply", schematic_path=led, verify=False, ops=[
            {"op": "place", "lib_id": "Device:R", "at": [101.6, 76.2], "value": "330", "rotation_deg": 90,
             "footprint": R, "as": "r"},
            {"op": "place", "lib_id": "Device:LED", "at": [127, 76.2], "footprint": "LED_SMD:LED_0805_2012Metric",
             "as": "d"},
            {"op": "wire", "from": "$r.2", "to": "$d.2"},
            {"op": "power", "pin": "$d.1", "power": "GND"},
        ])
        syms = {Path(led).name: await call("list_schematic_symbols", schematic_path=led)}
        print("   led sheet refs:", [x["ref"] for x in syms["led.kicad_sch"]])
        # sheet pins: power out, LED inputs; label the child side onto the right pins
        res = await call("sch_apply", schematic_path=root, ops=[
            {"op": "sheet_pin", "sheet": "Power", "name": "VIN", "shape": "input", "child_pin": "U1.3"},
            {"op": "sheet_pin", "sheet": "LED_A", "name": "IN", "shape": "input", "child_pin": "R1.1"},
            {"op": "connect", "pin": "J1.1", "net": "VIN"},
            {"op": "connect", "pin": "Power.VIN", "net": "VIN"},
            {"op": "power", "pin": "J1.4", "power": "GND"},
            {"op": "connect", "pin": "J1.2", "net": "CH_A"},
            {"op": "connect", "pin": "LED_A.IN", "net": "CH_A"},
            {"op": "power_flag", "pin": "J1.1"},
            {"op": "power_flag", "pin": "J1.4"},
        ])
        # LED_B shares led.kicad_sch, so it needs the IN pin too (label already exists in the child)
        await call("add_sheet_pin", schematic_path=root, sheet="LED_B", name="IN", shape="input")
        await call("sch_apply", schematic_path=root, verify=False, ops=[
            {"op": "connect", "pin": "J1.3", "net": "CH_B"}, {"op": "connect", "pin": "LED_B.IN", "net": "CH_B"}])
        nl = await call("get_netlist", schematic_path=led)  # sub-sheet path: should still give the whole project
        refs = sorted(c["ref"] for c in nl["components"])
        print("   netlist refs:", refs)
        check(len(refs) == len(set(refs)), "references unique across the project")
        check(sum(r.startswith("R") for r in refs) == 2 and sum(r.startswith("D") for r in refs) == 2,
              "the reused LED sheet yields two resistors and two LEDs")
        check("U1" in refs and "C1" in refs and "J1" in refs, "power sheet and root parts in netlist")
        nets = {n["name"]: n["pins"] for n in nl["nets"]}
        vin = next((v for k, v in nets.items() if k.endswith("VIN")), [])
        print("   VIN net:", vin)
        check("J1.1" in vin and "U1.3" in vin, "VIN crosses root -> Power sheet through the sheet pin")
        cha = next((v for k, v in nets.items() if k.endswith("CH_A")), [])
        check("J1.2" in cha and any(p.startswith("R") and p.endswith(".1") for p in cha),
              f"CH_A reaches LED_A's resistor ({cha})")
        erc = await call("run_erc", schematic_path=led)
        print("   ERC:", erc["violations"], [d["description"] for d in erc["details"]][:8])
        check(erc["violations"] == 0, "ERC clean across all sheets")
        lint = await call("lint_schematic", schematic_path=led)
        print("   lint:", [(i["kind"], i.get("label") or i.get("pin") or i.get("ref")) for i in lint["issues"]])
        check(lint["errors"] == 0 and lint["sheets"] == 3, f"lint: no errors over 3 sheet files ({lint['errors']})")

        await call("set_board_outline", board_path=pcb, x_mm=100, y_mm=100, width_mm=40, height_mm=30)
        sy = await call("sync_pcb_from_schematic", schematic_path=led)
        print("   sync:", sy["added"], "missing fp:", sy["symbols_without_footprint"])
        check(sorted(sy["added"]) == sorted(r for r in refs if not r.startswith("#")), "sync placed every part")
        # each footprint knows its sheet, as KiCad's own Update PCB writes it (group by sheet, cross-probe)
        import re
        text = Path(pcb).read_text(encoding="utf-8")
        where = {}
        for blk in text.split("\n\t(footprint ")[1:]:
            ref = re.search(r'\(property "Reference" "([^"]+)"', blk).group(1)
            name = re.search(r'\(sheetname "([^"]*)"\)', blk)
            file = re.search(r'\(sheetfile "([^"]*)"\)', blk)
            where[ref] = (name and name.group(1), file and file.group(1))
        print("   sheets:", where)
        check(where.get("J1") == ("/", "hier.kicad_sch"), f"root part J1 on the root sheet ({where.get('J1')})")
        check(where.get("U1") == ("/Power/", "Power.kicad_sch"), f"U1 on the Power sheet ({where.get('U1')})")
        leds = sorted(v for r, v in where.items() if r.startswith("D"))
        check(leds == [("/LED_A/", "led.kicad_sch"), ("/LED_B/", "led.kicad_sch")],
              f"each LED copy names its own sheet instance ({leds})")
        # KiCad's own schematic-parity check finds nothing to update: fields (Description, Datasheet)
        # and attributes (exclude from BOM) all came across
        drc = await call("run_drc", board_path=pcb, max_items=50)
        print("   parity:", drc["schematic_parity"], [d["description"] for d in drc.get("parity_details", [])][:6])
        check(drc["schematic_parity"] == 0 and "parity_details" in drc,
              f"board matches the schematic after sync ({drc['schematic_parity']} differences)")
        print("\nFILES:", work)
    print("\nRESULT:", "PASS" if not FAIL else f"{len(FAIL)} FAILURES: {FAIL}")
    sys.exit(1 if FAIL else 0)


asyncio.run(main())
