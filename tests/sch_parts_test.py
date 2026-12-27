"""Custom symbol + footprint, lint, annotate, title block. Run: .venv/Scripts/python.exe tests/sch_parts_test.py"""
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import kicad_mcp  # noqa: F401,E402
from kicad_mcp.lib import custom_parts as CP  # noqa: E402
from kicad_mcp.sch import schematic as SC  # noqa: E402
from kicad_mcp.sch import schematic_extra as SX  # noqa: E402
from kicad_mcp.app import load  # noqa: E402
from kicad_mcp.checks.cli_tools import run_erc  # noqa: E402
from kicad_mcp.design.project import create_project  # noqa: E402
from kicad_mcp.design.sync import sync_pcb_from_schematic  # noqa: E402

fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def kinds(lint):
    out = {}
    for i in lint["issues"]:
        out[i["kind"]] = out.get(i["kind"], 0) + 1
    return out


work = Path(tempfile.mkdtemp(prefix="kicad_parts_"))
try:
    proj = create_project(str(work), "chip")
    sch, pcb = proj["schematic"], proj["board"]

    # --- footprints
    so = CP.create_footprint(sch, "SOIC8_custom", pattern={"kind": "dual", "pins": 8, "pitch_mm": 1.27,
                                                          "span_mm": 5.4, "pad_mm": [1.55, 0.6]},
                             body_mm=[3.9, 4.9], description="test SOIC-8")
    check(so["pads"] == 8 and so["footprint"] == "chip_lib:SOIC8_custom", f"SOIC footprint {so}")
    hdr = CP.create_footprint(sch, "HDR4", pattern={"kind": "row", "pins": 4, "pitch_mm": 2.54,
                                                    "pad_mm": [1.7, 1.7], "drill_mm": 1.0})
    check(hdr["pads"] == 4, f"header footprint {hdr}")
    qfn = CP.create_footprint(sch, "QFN16", pattern={"kind": "quad", "pins": 16, "pitch_mm": 0.5, "span_mm": 3.0,
                                                     "pad_mm": [0.7, 0.25], "thermal_pad_mm": [1.7, 1.7]})
    check(qfn["pads"] == 17, f"QFN + thermal pad {qfn['pads']}")
    try:
        CP.create_footprint(sch, "SOIC8_custom", pattern={"kind": "row", "pins": 2})
        check(False, "refuses to overwrite")
    except FileExistsError:
        check(True, "refuses to overwrite")
    try:
        CP.create_footprint(sch, "bad name", pattern={"kind": "row", "pins": 2})
        check(False, "rejects bad name")
    except ValueError:
        check(True, "rejects bad name")
    fp_table = (work / "fp-lib-table").read_text()
    check(fp_table.count('(name "chip_lib")') == 1, "fp-lib-table registered once")

    # --- symbol
    pins = [{"number": "1", "name": "VCC", "type": "power_in"}, {"number": "2", "name": "SDA", "type": "bidirectional"},
            {"number": "3", "name": "SCL", "type": "input"}, {"number": "4", "name": "GND", "type": "power_in"},
            {"number": "5", "name": "INT", "type": "open_collector"}, {"number": "6", "name": "EN", "type": "input"},
            {"number": "7", "name": "OUT", "type": "output"}, {"number": "8", "name": "NC", "type": "no_connect"}]
    sy = CP.create_symbol(sch, "MYCHIP", pins, footprint=so["footprint"], description="test chip")
    check(sy["lib_id"] == "chip_lib:MYCHIP" and sy["pins_by_side"]["top"] == ["1"] and sy["pins_by_side"]["bottom"] == ["4"],
          f"symbol sides {sy['pins_by_side']}")
    try:
        CP.create_symbol(sch, "X", [{"number": "1"}, {"number": "1"}])
        check(False, "duplicate pin numbers rejected")
    except ValueError:
        check(True, "duplicate pin numbers rejected")

    # --- use it in a schematic
    u = SC.add_symbol(sch, "chip_lib:MYCHIP", 101.6, 76.2)
    pinxy = {p["pin"]: (p["x_mm"], p["y_mm"]) for p in u["pins"]}
    on_grid = all(abs(v / 1.27 - round(v / 1.27)) < 1e-3 for xy in pinxy.values() for v in xy)
    check(on_grid, "all symbol pins on the 1.27 grid")
    SC.add_symbol(sch, "chip_lib:MYCHIP", 152.4, 76.2)
    SC.add_symbol(sch, "Device:R", 76.2, 50.8, value="4k7")  # no footprint -> lint warning
    for ref in ("U1", "U2"):
        SC.connect_power(sch, f"{ref}.1", "+3V3")
        SC.connect_power(sch, f"{ref}.4", "GND")
        for n, net in (("2", "SDA"), ("3", "SCL"), ("5", "INT"), ("6", "EN"), ("7", f"OUT_{ref}")):
            SC.label_pin(sch, f"{ref}.{n}", net)
        SC.add_no_connect(sch, f"{ref}.8")
    SC.label_pin(sch, "R1.1", "SDA")
    SC.connect_power(sch, "R1.2", "+3V3")
    SC.add_label(sch, "FLOATING", 200.66, 120.65)       # floating label
    SC.add_wire(sch, [[60.96, 101.6], [71.12, 101.6]])  # dangling wire
    SC.add_symbol(sch, "Device:C", 50.8, 101.6, footprint="Capacitor_SMD:C_0805_2012Metric")
    t = Path(sch).read_text(encoding="utf-8")  # simulate a symbol pasted in un-annotated
    Path(sch).write_text(t.replace('"C1"', '"C?"'), encoding="utf-8")

    lint = SX.lint_schematic(sch)
    k = kinds(lint)
    print("   lint:", k)
    check(k.get("no_footprint") == 1, "lint: R1 has no footprint")
    check(k.get("floating_label") == 1, "lint: floating label found")
    check(k.get("dangling_wire_end", 0) >= 2, "lint: dangling wire ends found")
    check(k.get("unannotated") == 1, "lint: C? unannotated")
    single = {i["label"] for i in lint["issues"] if i["kind"] == "single_local_label"}
    check({"OUT_U1", "OUT_U2", "FLOATING"} <= single and "SDA" not in single, f"lint: single labels {sorted(single)}")
    check("duplicate_reference" not in k, "lint: no duplicate refs")

    an = SX.annotate_schematic(sch)
    check([(c["from"], c["to"]) for c in an["changes"]] == [("C?", "C1")], f"annotate {an['changes']}")
    an2 = SX.annotate_schematic(sch, reset=True, order="x")
    ch = {c["from"]: c["to"] for c in an2["changes"]}
    check(ch.get("U1") == "U1" and ch.get("U2") == "U2" and ch.get("C1") == "C1", f"reset annotate keeps x order {ch}")
    check("unannotated" not in kinds(SX.lint_schematic(sch)), "lint clean of unannotated after annotate")

    SX.set_title_block(sch, title="Chip test", rev="A", company="kicad-mcp", comments=["first", "second"])
    SX.set_title_block(sch, rev="B")
    SX.set_paper(sch, "A3")
    SX.add_schematic_text(sch, "I2C pull-ups: 4k7", 76.2, 40.64, bold=True)
    text = Path(sch).read_text(encoding="utf-8")
    check('(title "Chip test")' in text and '(rev "B")' in text and '(comment 2 "second")' in text,
          "title block kept old values and updated rev")
    check('(paper "A3")' in text and "I2C pull-ups" in text, "paper + text")

    erc = run_erc(sch)
    descr = [d["description"] for d in erc.get("details", [])]
    print("   ERC:", erc.get("violations"), descr[:6])
    check(not any("Symbol" in d and "library" in d.lower() for d in descr), "ERC finds the project library symbol")

    sync = sync_pcb_from_schematic(sch)
    b = load(pcb)
    u1 = b.FindFootprintByReference("U1")
    check(u1 is not None and str(u1.GetFPID().GetLibItemName()) == "SOIC8_custom", "sync placed the custom footprint")
    nets = {p.GetNumber(): p.GetNetname() for p in u1.Pads()} if u1 else {}
    check(nets.get("2") == "/SDA" and nets.get("4") == "GND", f"custom footprint pads netted {nets}")
finally:
    shutil.rmtree(work, ignore_errors=True)

print("RESULT:", "PASS" if not fails else f"{len(fails)} FAILURES: {fails}")
sys.exit(1 if fails else 0)
