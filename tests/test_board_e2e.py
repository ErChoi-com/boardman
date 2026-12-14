"""SenseNode-F103 from its netlist to a JLCPCB order-ready package, one stage per test.

The board (tests/testdata/e2e_board/board.net): STM32F103 + BME280 on I2C, USB-C power through an
AP2112K 3.3 V LDO, an 8 MHz crystal, a reset button, a status LED and an SWD/UART header, every
part with its LCSC number. It is built once per run in a temporary folder and every stage checks
its own step, so a failure names the stage that broke:

  01 netlist      the request parses, every part has an LCSC number
  02 schematic    built and laid out; ERC has no error
  03 nets         the schematic's netlist is the request, with the request's net names
  04 board        synced: every pad on its net, LCSC numbers on the footprints
  05 placement    every part inside the outline, no courtyard overlap
  06 routing      every connection routed; DRC clean with zones refilled
  07 checks       check_board: ERC, voltages, design maths, worst case, stress, signals,
                  drawing, PCB, copper (the intent carries the loads and the LDO's datasheet data)
  08 pins         the firmware's pin file matches the board
  09 firmware     the test firmware boots on a Renode model of the board, reads the BME280 and blinks
  10 package      Gerbers + drill match the board; BOM and CPL are complete and right
  11 cost         the cost of a batch, from a price record, adds up
  12 edits        value, footprint, position and a pin's net changed, routing repaired, package
                  and firmware run regenerated: each change shows up where it should

A stage that needs an external tool fails with the tool's name when it is missing.
"""
from __future__ import annotations

import atexit
import csv
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp.app import load
from kicad_mcp.netlist_design import check, parse

HERE = Path(__file__).parent
DATA = HERE / "testdata" / "e2e_board"
FW = HERE / "testdata" / "e2e_fw"
NAME = "sensenode"
OUTLINE = (100.0, 100.0, 40.0, 30.0)  # x, y, width, height mm

# what the design needs beyond the netlist's own intent, for check_board's stress and copper checks
INTENT_ADD = {
    "loads": {"+3V3": 0.08},  # STM32F103 at 72 MHz (~40 mA), BME280, LED, margin
    # AP2112K-3.3, Diodes Inc. datasheet DS39724 rev 2-2: 600 mA, dropout 400 mV max at 600 mA,
    # Iq 80 uA max, Tj 150 C, theta-JA 184 C/W (SOT25)
    "parts": {"U2": {"kind": "linear", "i_max": 0.6, "vdo": 0.4, "iq": 0.00008, "tj_max": 150, "theta_ja": 184}},
}
PINS = {"mcu": "STM32F103C8Tx", "pins": {
    "PC13": {"function": "GPIO_Output", "label": "LED_K"},
    "PB6": {"function": "I2C1_SCL"}, "PB7": {"function": "I2C1_SDA"},
    "PA9": {"function": "USART1_TX"}, "PA10": {"function": "USART1_RX"},
    "PA13": {"function": "SYS_JTMS-SWDIO"}, "PA14": {"function": "SYS_JTCK-SWCLK"},
    "PA11": {"function": "USB_DM"}, "PA12": {"function": "USB_DP"}}}

_ROOT = Path(tempfile.mkdtemp(prefix="tracewright_e2e_"))
atexit.register(shutil.rmtree, _ROOT, ignore_errors=True)
_DONE: dict[str, object] = {}


def need(tool: str) -> str:
    """The path of an external program, or a failure that names it."""
    p = shutil.which(tool)
    assert p, f"{tool} is not installed or not on PATH: see the README's setup section"
    return p


def _stage(name: str, build):
    """Run a build step once; a step whose earlier step failed fails with that step's name."""
    if name not in _DONE:
        try:
            _DONE[name] = ("ok", build())
        except BaseException as e:  # noqa: BLE001  (kept, so later stages name it)
            _DONE[name] = ("failed", e)
            raise
    state, v = _DONE[name]
    if state == "failed":
        raise AssertionError(f"stage {name!r} failed earlier: {type(v).__name__}: {v}") from v
    return v


def _request() -> dict:
    return _stage("request", lambda: check(parse((DATA / "board.net").read_text(encoding="utf-8"))) +
                  (parse((DATA / "board.net").read_text(encoding="utf-8")),))


def _project() -> dict:
    def build():
        from kicad_mcp.netlist_design import design_from_netlist
        need("kicad-cli")
        r = design_from_netlist(str(_ROOT / "p"), NAME, (DATA / "board.net").read_text(encoding="utf-8"))
        d = _ROOT / "p"
        it = json.loads((d / "intent.json").read_text(encoding="utf-8"))
        it.update(INTENT_ADD)
        (d / "intent.json").write_text(json.dumps(it, indent=1), encoding="utf-8")
        return {"result": r, "dir": d, "sch": str(d / f"{NAME}.kicad_sch"), "pcb": str(d / f"{NAME}.kicad_pcb")}
    return _stage("schematic", build)


def _placed() -> dict:
    def build():
        from kicad_mcp.board import set_board_outline
        from kicad_mcp.layout import auto_place
        p = _project()
        set_board_outline(p["pcb"], *OUTLINE, corner_radius_mm=1.0)
        return auto_place(p["pcb"], seed=1)
    return _stage("placement", build)


def _routed() -> dict:
    def build():
        from kicad_mcp.board_repair import repair_routing
        from kicad_mcp.cli_tools import run_drc
        from kicad_mcp.guided_route import route_board
        from kicad_mcp.layout import tidy_silkscreen
        from kicad_mcp.routing import add_zone
        _placed()
        pcb = _project()["pcb"]
        add_zone(pcb, "GND", layer="B.Cu", fill=False)
        r = route_board(pcb)
        # route_board works to a time budget, so under load it can leave a stub or a connection;
        # repair_routing (a no-op on a clean board) finishes the job, as an agent would
        fix = repair_routing(pcb)
        tidy_silkscreen(pcb)
        return {"route": r, "repair": fix, "drc": run_drc(pcb, refill_zones=True, max_items=50)}
    return _stage("routing", build)


def _elf(out: Path) -> str:
    gcc = need("arm-none-eabi-gcc")
    out.mkdir(parents=True, exist_ok=True)
    elf = out / "fw.elf"
    subprocess.run([gcc, "-mcpu=cortex-m3", "-mthumb", "-Os", "-nostdlib", "-ffreestanding",
                    f"-Wl,-T,{FW / 'fw.ld'}", "-Wl,--build-id=none", "-o", str(elf), str(FW / "fw.c")],
                   check=True, capture_output=True, text=True)
    return str(elf)


def _pins_file() -> str:
    f = _ROOT / "pins.json"
    f.write_text(json.dumps(PINS), encoding="utf-8")
    return str(f)


def _run(sch: str, out: Path) -> dict:
    from kicad_mcp.firmware import run_firmware
    need("renode")
    return run_firmware(sch, _elf(out), firmware=_pins_file(), seconds=0.5, out_dir=str(out / "renode"))


def _package(pcb: str) -> dict:
    from kicad_mcp.fab import fab_package
    return fab_package(pcb)


def _csv(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _netlist(sch: str) -> dict[str, frozenset]:
    from kicad_mcp.sch_nets import _nets
    return {n.lstrip("/"): ns for n, ns in _nets(sch).items()}


def _pad_nets(pcb: str) -> dict[tuple, str]:
    b = load(pcb)
    return {(fp.GetReference(), p.GetNumber()): p.GetNetname().lstrip("/") for fp in b.GetFootprints()
            for p in fp.Pads() if p.GetNumber()}


def _erc_errors(sch: str) -> list:
    from kicad_mcp.cli_tools import run_erc
    rep = json.loads(Path(run_erc(sch)["report"]).read_text(encoding="utf-8"))
    return [(v["type"], [i["description"] for i in v["items"]]) for s in rep.get("sheets", [])
            for v in s.get("violations", []) if v.get("severity") == "error"]


# ----------------------------------------------------------------------------------------- stages
def test_01_netlist_parses_with_a_part_number_on_every_part():
    """The request is valid, and every part carries an LCSC number for assembly. Fails on a parse
    error or a part the fab would have to ask about."""
    res, errs, d = _request()
    assert errs == [], errs
    assert (len(res["parts"]), len(res["nets"])) == (29, 21), (len(res["parts"]), len(res["nets"]))
    missing = sorted(set(res["parts"]) - {r for r, f in d["fields"].items() if f.get("LCSC", "").startswith("C")})
    assert not missing, f"no LCSC number: {missing}"


def test_02_schematic_is_built_with_no_erc_error():
    """design_from_netlist writes the schematic and synced board; ERC finds no error. Fails on any
    ERC error (each named)."""
    p = _project()
    assert p["result"]["ok"] and Path(p["sch"]).is_file() and Path(p["pcb"]).is_file(), p["result"]
    assert _erc_errors(p["sch"]) == []


def test_03_schematic_netlist_is_the_request():
    """KiCad's own netlist of the schematic joins exactly the pins the request joins, under the
    request's names (no 'Net-(...)' names for a named net). Fails on a missing, extra, merged or
    renamed net."""
    res, _, d = _request()
    got = _netlist(_project()["sch"])
    want = {n: frozenset(tuple(p.rsplit(".", 1)) for p in pins) for n, pins in res["nets"].items()}
    by_pins = {ns: n for n, ns in got.items()}
    wrong = {n: by_pins.get(ns, "not one net") for n, ns in want.items() if by_pins.get(ns) != n}
    assert not wrong, f"request net -> schematic net: {wrong}"
    extra = {n for n, ns in got.items() if len(ns) > 1 and n not in want}
    assert not extra, f"nets the request doesn't have: {sorted(extra)}"


def test_04_board_is_synced_with_nets_and_part_numbers():
    """Every requested pin's pad is on its net on the board, and each footprint carries the LCSC
    number of its symbol. Fails on a pad on the wrong net or a lost part number."""
    res, _, d = _request()
    pads = _pad_nets(_project()["pcb"])
    wrong = [(p, n, pads.get(tuple(p.rsplit(".", 1)))) for n, pins in res["nets"].items() for p in pins
             if pads.get(tuple(p.rsplit(".", 1))) != n]
    assert not wrong, wrong[:10]
    fields = {fp.GetReference(): fp.GetFieldText("LCSC") if fp.HasField("LCSC") else ""
              for fp in load(_project()["pcb"]).GetFootprints()}
    lost = {r: (fields.get(r), f["LCSC"]) for r, f in d["fields"].items() if fields.get(r) != f["LCSC"]}
    assert not lost, lost


def test_05_placement_keeps_every_part_on_the_board_without_overlap():
    """auto_place puts every footprint's courtyard inside the outline with none overlapping another.
    Fails on a part off the board or an overlap."""
    import pcbnew
    r = _placed()
    assert not r.get("overlaps_after") and not r.get("unplaced"), {k: r.get(k) for k in ("overlaps_after", "unplaced")}
    x, y, w, h = (v * 1e6 for v in OUTLINE)
    b = load(_project()["pcb"])
    out = []
    for fp in b.GetFootprints():
        bb = fp.GetCourtyard(pcbnew.F_CrtYd if not fp.IsFlipped() else pcbnew.B_CrtYd).BBox()
        if bb.GetWidth() == 0:
            bb = fp.GetBoundingBox(False)
        if bb.GetLeft() < x or bb.GetTop() < y or bb.GetRight() > x + w or bb.GetBottom() > y + h:
            out.append(fp.GetReference())
    assert not out, f"outside the outline: {out}"


def test_06_routing_completes_with_a_clean_drc():
    """route_board, then repair_routing, route every connection; KiCad's DRC, zones refilled,
    finds no violation and nothing unconnected. Fails on any unrouted net or DRC violation (each
    listed), with what route_board left for repair."""
    r = _routed()
    left = {k: r["route"].get(k) for k in ("failed", "drc")}
    assert r["repair"]["failed"] == [], (r["repair"]["failed"], left)
    d = r["drc"]
    assert (d["violations"], d["unconnected"]) == (0, 0), (d["details"][:10], left)


def test_07_board_checks_pass():
    """check_board with the design intent: every section passes. Fails with each section's
    failures."""
    from kicad_mcp.design_check import check_board
    _routed()
    r = check_board(_project()["sch"])
    bad = {n: s["failures"] for n, s in r["sections"].items() if not s["passed"]}
    assert r["passed"] and not bad, bad


def test_08_firmware_pins_match_the_board():
    """The firmware's pin file (LED on PC13, I2C1 on PB6/PB7, USART1, SWD, USB) matches the
    schematic. Fails on a pin wired elsewhere or a wrong chip."""
    from kicad_mcp.firmware import check_firmware_pins
    r = check_firmware_pins(_project()["sch"], _pins_file())
    assert r["passed"], r["findings"]


def test_09_firmware_boots_reads_the_sensor_and_blinks():
    """The test firmware runs on Renode's model of this board: it prints its banner, reads the
    BME280's chip id (0x60) at the address its SDO strap sets (0x76), and toggles the LED. Fails if
    it doesn't boot, the sensor doesn't answer or the LED never changes."""
    r = _stage("firmware", lambda: _run(_project()["sch"], _ROOT / "fw"))
    text = "".join(r["uart"].values())
    assert "tracewright e2e: hello" in text and "BME280 id 0x60" in text, (text, r["errors"])
    assert len({x["on"] for x in r["leds"] if x["led"] == "D1"}) == 2, r["leds"]


def _check_package(pcb: str) -> dict:
    """fab_package with no waiver, checked against the board itself."""
    from kicad_mcp.gerber_view import compare_gerbers_to_board
    r = _package(pcb)
    assert r["ok"] and not r.get("warning") and "parts_without_part_number" not in r, r
    with zipfile.ZipFile(r["zip"]) as z:
        names = z.namelist()
    assert any("-Edge_Cuts." in n for n in names) and sum(n.endswith(".drl") for n in names) >= 1, names
    g = compare_gerbers_to_board(str(Path(r["dir"]) / "gerbers"), pcb)
    assert g["ok"] and not g["mismatches"], g
    b = load(pcb)
    fps = {fp.GetReference(): fp for fp in b.GetFootprints()}
    bom = _csv(r["bom"])
    refs = [x.strip() for row in bom for x in row["Designator"].split(",")]
    assert sorted(refs) == sorted(fps) and len(refs) == len(set(refs)), "BOM must list every part once"
    for row in bom:
        for ref in row["Designator"].split(","):
            fp = fps[ref]
            assert (row["Comment"], row["LCSC Part #"]) == (fp.GetValue(), fp.GetFieldText("LCSC")), (ref, row)
    cpl = _csv(r["cpl"])
    assert sorted(c["Designator"] for c in cpl) == sorted(fps), "CPL must place every part once"
    for c in cpl:
        cx, cy = _pad_centre(fps[c["Designator"]])
        assert abs(float(c["Mid X"]) - cx) < 1e-3 and abs(float(c["Mid Y"]) + cy) < 1e-3, (c, cx, -cy)
    return {**r, "bom_rows": bom, "cpl_rows": cpl}


def test_10_order_package_is_complete_and_matches_the_board():
    """Gerbers and drill zipped and matching the board (outline, holes, copper); the BOM lists
    every part once with its value and LCSC number; the CPL places every part once at the middle of
    its pads with Y negated. Fails on any mismatch."""
    _routed()
    _stage("package", lambda: _check_package(_project()["pcb"]))


def test_11_cost_of_a_batch_adds_up():
    """Every BOM line priced from a price record (test prices, not real ones): for 10 boards the
    total is the sum of each line's parts at its price break plus the PCB quote, with nothing
    missing. Fails on a wrong sum or a line left unpriced."""
    from kicad_mcp.cost import estimate_cost, record_price
    pkg = _stage("package", lambda: _check_package(_project()["pcb"]))
    store = str(_ROOT / "prices.json")
    want = 0.0
    for i, row in enumerate(pkg["bom_rows"]):
        unit, bulk = 0.01 * (i + 1), 0.005 * (i + 1)
        record_price(row["LCSC Part #"], "lcsc", [[1, unit], [50, bulk]], "test price", store=store)
        n = 10 * len(row["Designator"].split(","))
        want += n * (bulk if n >= 50 else unit)
    pcb = {"item": "PCB, 10 pcs", "cost": 5.0, "currency": "USD", "source": "test quote"}
    r = estimate_cost(_project()["pcb"], 10, extra=[pcb], store=store)
    assert r["complete"] and not (r["no_price"] or r["no_part_number"] or r["stale"]), r
    assert abs(r["total"]["USD"] - round(want + 5.0, 2)) < 0.006, (r["total"], want + 5.0)


def _free_move(pcb, refs, steps=(1.27, 2.54)):
    """The first of `refs` and a move of one of `steps` mm along x or y that keeps its courtyard,
    plus 0.25 mm, clear of every other courtyard and inside the outline: (ref, dx, dy). So the
    edit tests a part moved into open board, which repair must reroute, not a collision."""
    import pcbnew
    b = load(pcb)

    def box(f):
        c = f.GetCourtyard(pcbnew.F_CrtYd)
        return c.BBox() if c.OutlineCount() else f.GetBoundingBox(False)
    fps = {f.GetReference(): f for f in b.GetFootprints()}
    edge = b.GetBoardEdgesBoundingBox()
    for ref in refs:
        others = [box(f) for r, f in fps.items() if r != ref]
        for step in steps:
            for dx, dy in ((step, 0), (-step, 0), (0, step), (0, -step)):
                m = box(fps[ref])
                m.Move(pcbnew.VECTOR2I(pcbnew.FromMM(dx), pcbnew.FromMM(dy)))
                m.Inflate(pcbnew.FromMM(0.25))
                if edge.Contains(m) and not any(m.Intersects(o) for o in others):
                    return ref, dx, dy
    raise AssertionError(f"none of {refs} has a free move of {steps} mm")


def test_12_edits_flow_through_to_the_package_and_the_firmware():
    """On a copy of the routed board: R10 becomes 4.7k (LCSC C23162, so it joins R8 and R9's BOM
    line), C7 moves to an 0805 footprint (LCSC C1779), a part is moved into open board, and the BME280's SDO strap is
    moved from GND to +3V3. After a sync and repair_routing: ERC has no error, DRC is clean, the
    package is complete again, the BOM and CPL show each change, and the firmware no longer finds
    the sensor at 0x76 (it now answers at 0x77). Fails on any change that doesn't arrive."""
    from kicad_mcp.board import move_footprint
    from kicad_mcp.board_repair import repair_routing
    from kicad_mcp.schematic import set_symbol_field
    from kicad_mcp.sch_nets import reconnect_pin
    from kicad_mcp.sync import sync_pcb_from_schematic
    _routed()
    d = _ROOT / "edit"
    shutil.copytree(_project()["dir"], d)
    sch, pcb = str(d / f"{NAME}.kicad_sch"), str(d / f"{NAME}.kicad_pcb")
    set_symbol_field(sch, "R10", "Value", "4.7k")
    set_symbol_field(sch, "R10", "LCSC", "C23162")
    set_symbol_field(sch, "C7", "Footprint", "Capacitor_SMD:C_0805_2012Metric")
    set_symbol_field(sch, "C7", "LCSC", "C1779")
    assert reconnect_pin(sch, "U3.SDO", "+3V3")["changed"]
    sync_pcb_from_schematic(sch, pcb)
    moved, dx, dy = _free_move(pcb, ["R6", "R5", "R7", "C1", "C2", "C3", "C4", "C6", "C8", "C9", "D1"])
    x0, y0 = _pad_centre(next(f for f in load(pcb).GetFootprints() if f.GetReference() == moved))
    move_footprint(pcb, moved, dx, dy, relative=True)
    rr = repair_routing(pcb)
    assert rr["drc"] == {"violations": 0, "unconnected": 0} and rr["failed"] == [], rr
    assert _erc_errors(sch) == []
    assert _pad_nets(pcb)[("U3", "5")] == "+3V3"
    pkg = _check_package(pcb)
    line = {r: row for row in pkg["bom_rows"] for r in row["Designator"].split(",")}
    assert line["R10"]["Designator"] == "R8,R9,R10" and line["R10"]["LCSC Part #"] == "C23162", line["R10"]
    assert line["C7"]["Footprint"] == "C_0805_2012Metric" and line["C7"]["LCSC Part #"] == "C1779", line["C7"]
    now = next(c for c in pkg["cpl_rows"] if c["Designator"] == moved)
    assert abs(float(now["Mid X"]) - (x0 + dx)) < 1e-3 and abs(float(now["Mid Y"]) + (y0 + dy)) < 1e-3, (now, x0 + dx, -(y0 + dy))
    fw = _run(sch, d / "fw")
    text = "".join(fw["uart"].values())
    assert "tracewright e2e: hello" in text and "BME280: no answer" in text, (text, fw["errors"])


def _pad_centre(fp) -> tuple[float, float]:
    """The centre of a footprint's plated pads in mm, KiCad's Y (down): where JLCPCB's CPL puts it."""
    import pcbnew
    at = [p.GetPosition() for p in fp.Pads() if p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH]
    xs, ys = [a.x for a in at], [a.y for a in at]
    return (min(xs) + max(xs)) / 2e6, (min(ys) + max(ys)) / 2e6
