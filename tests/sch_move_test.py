"""move_schematic_symbol drags wires: the netlist must be identical before and after moves.
Run: .venv/Scripts/python.exe tests/sch_move_test.py"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import kicad_mcp  # noqa: F401,E402
from kicad_mcp.sch import sch_move as MV  # noqa: E402
from kicad_mcp.sch import schematic as SC  # noqa: E402
from kicad_mcp.sch import schematic_extra as SX  # noqa: E402
from kicad_mcp.design.project import create_project  # noqa: E402
from kicad_mcp.design.sync import get_netlist  # noqa: E402

fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def nets(sch):
    nl = get_netlist(sch)
    out = {}
    for n in nl["nets"]:
        nodes = tuple(sorted(n["pins"]))
        if len(nodes) > 1 or not n["name"].startswith("unconnected"):
            out[nodes] = n["name"]
    return sorted(out.items())


def lint_bad(sch):
    return [i for i in SX.lint_schematic(sch)["issues"]
            if i["kind"] in ("dangling_wire_end", "floating_label", "zero_length_wire")]


work = Path(tempfile.mkdtemp(prefix="kicad_move_"))
try:
    sch = create_project(str(work), "mv")["schematic"]
    SC.add_symbol(sch, "Device:R", 101.6, 76.2, value="1k")
    SC.add_symbol(sch, "Device:C", 127, 88.9, value="100n")
    SC.add_symbol(sch, "Device:LED", 76.2, 101.6)
    SC.label_pin(sch, "R1.1", "IN")
    SC.connect_pins(sch, "R1.2", "C1.1")
    SC.connect_power(sch, "C1.2", "GND")
    SC.connect_pins(sch, "R1.2", "D1.2")
    SC.connect_power(sch, "D1.1", "GND")
    SC.label_pin(sch, "C1.1", "OUT")
    before = nets(sch)
    print("   nets:", [(n, len(k)) for k, n in before])
    check(not lint_bad(sch), "start: no dangling wires")

    r = MV.move_schematic_symbol(sch, "R1", 12.7, 7.62, relative=True)
    print("   move R1:", {k: r[k] for k in ("x_mm", "y_mm", "wires_moved", "wires_rerouted")})
    check(nets(sch) == before, "netlist unchanged after moving R1")
    check(r["wires_moved"] >= 1 and r["wires_rerouted"] >= 1, "label stub moved rigidly, link wires rerouted")
    check(not lint_bad(sch), f"no dangling wires after move: {lint_bad(sch)[:3]}")

    r = MV.move_schematic_symbol(sch, "C1", 139.7, 63.5)
    check(nets(sch) == before, "netlist unchanged after moving C1 (power stub and label follow)")
    r = MV.move_schematic_symbol(sch, "D1", 76.2, 101.6, rotation_deg=90)
    check(nets(sch) == before, "netlist unchanged after rotating D1")
    check(not lint_bad(sch), f"no dangling wires after rotate: {lint_bad(sch)[:3]}")

    r = MV.move_schematic_symbol(sch, "R1", 25.4, 0, relative=True, drag_wires=False)
    check(nets(sch) != before, "drag_wires=False leaves the wires behind (connectivity changes)")
finally:
    shutil.rmtree(work, ignore_errors=True)

print("RESULT:", "PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
sys.exit(1 if fails else 0)
