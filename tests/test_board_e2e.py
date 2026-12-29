"""SenseNode-F103 from its netlist to a JLCPCB order-ready package, one stage per test.

The board (tests/testdata/e2e_board/board.net): STM32F103 + BME280 on I2C, USB-C power through an
AP2112K 3.3 V LDO, an 8 MHz crystal, a reset button, a user button, a status LED and an SWD/UART
header, every
part with its LCSC number. It is built once per run in a temporary folder and every stage checks
its own step, so a failure names the stage that broke:

  01 netlist      the request parses, every part has an LCSC number
  02 schematic    built and laid out; ERC has no error
  03 nets         the schematic's netlist is the request, with the request's net names
  04 board        synced: every pad on its net, LCSC numbers on the footprints
  05 placement    every part inside the outline, no courtyard overlap
  06 routing      every connection routed; DRC clean with zones refilled
  07 checks       check_board: ERC, voltages, design maths, worst case, stress, signals, PCB
                  (edge connectors on the edge), copper (the intent carries the loads and the
                  LDO's datasheet data)
  07b maths       every design formula the board calls for is worked out from datasheet values and
                  in range: LED current, crystal load and start-up margin, I2C rise time and sink
                  current, USB-C Rd and the USB pull-up; capacitors within their voltage rating
  07c drawing     the schematic drawing is clean under the STYLE bar
  08 pins         the firmware's pin file matches the board
  09 firmware     the test firmware on a Renode model built from the board: the LED blinks on the
                  pin D1 is wired to, the sensor answers at its strap address and its temperature
                  comes through, the console is on the UART that reaches the header, and the
                  button and typed text are read
  09b mismatch    firmware built for another LED pin, button pin, UART or sensor address fails 09
  10 package      Gerbers + drill match the board; BOM and CPL are complete and right
  10b 3D          every part has a 3D model on this machine, but the one KiCad's library lacks (named)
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
from kicad_mcp.app import KICAD_CLI, load
from kicad_mcp.checks.design_check import _SECTIONS
from kicad_mcp.design.netlist_design import check, parse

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
    "nets": {"BOOT0": [0, 0.3], "NRST": [3.0, 3.4]},  # boots from flash; out of reset
}
# DC voltages: the rails, and the two straps the chip reads at reset (RM0008: BOOT0 low boots
# from flash; NRST is held high by R7 until SW1 pulls it low)
# the drawing bar a person reading the schematic holds it to: on top of the check's own rules (power
# up, ground down, decaps wired at their pins, no text on text, power entering on the left, flow left
# to right), no wires crossing: a net that would cross is a pair of labels
STYLE = {"max_crossings": 0}
VOLTS = {"VBUS": [4.75, 5.25], "+3V3": [3.2, 3.4], "BOOT0": [0, 0.3], "NRST": [3.0, 3.4]}
# Nets ngspice can't solve: each is driven by U1 or J1, which have no SPICE model (LED_A through
# D1 from U1's LED_K, BTN by U1's internal pull-up). Not checked by voltage; the design maths stage
# works out the LED current, and the firmware stage drives LED_K, BTN, I2C and UART.
NO_MODEL = {"USB_DP", "USB_DN", "DP", "DN", "UART_TX", "UART_RX", "SWDIO", "SWCLK", "OSC_IN", "OSC_OUT",
            "LED_K", "LED_A", "I2C_SDA", "I2C_SCL", "CC1", "CC2", "BTN"}
# The design maths this board calls for (check, where), each worked out from datasheet values in the
# intent (board.net's intent line says where each value comes from)
MATHS = {("regulator_output", "U2"), ("led_current", "D1"), ("crystal_load", "Y1"), ("osc_margin", "Y1"),
         ("i2c_rise", "I2C_SCL"), ("i2c_sink", "I2C_SCL"), ("i2c_bus_capacitance", "I2C_SCL"),
         ("i2c_rise", "I2C_SDA"), ("i2c_sink", "I2C_SDA"), ("i2c_bus_capacitance", "I2C_SDA"),
         ("usb_cc_rd", "CC1"), ("usb_cc_rd", "CC2"), ("usb_pullup", "DP"), ("usb_pullup_rail", "+3V3"),
         ("usb_data_lines", "J1"), ("usb_data_order", "USB_DP"), ("usb_data_order", "USB_DN")}
# Passives on nets ngspice can't solve: check_stress names them as unchecked
UNSIMULATED = {("cap_voltage", "C10"), ("cap_voltage", "C11"),
               *(("resistor_power", f"R{i}") for i in (1, 2, 3, 4, 5, 8, 9, 10))}
# the firmware run: a temperature the simulated BME280 reads, then the user button and the console
TEMP_C = 23.45
FW_INPUTS = [{"at": 0.2, "press": "SW2"}, {"at": 0.3, "release": "SW2"}, {"at": 0.35, "text": "ping\r"}]
PINS = {"mcu": "STM32F103C8Tx", "pins": {
    "PC13": {"function": "GPIO_Output", "label": "LED_K"},
    "PB6": {"function": "I2C1_SCL"}, "PB7": {"function": "I2C1_SDA"},
    "PA9": {"function": "USART1_TX"}, "PA10": {"function": "USART1_RX"},
    "PA13": {"function": "SYS_JTMS-SWDIO"}, "PA14": {"function": "SYS_JTCK-SWCLK"},
    "PA11": {"function": "USB_DM"}, "PA12": {"function": "USB_DP"},
    "PA0": {"function": "GPIO_Input", "label": "BTN", "pull": "up"}}}

_ROOT = Path(tempfile.mkdtemp(prefix="boardman_e2e_"))
atexit.register(shutil.rmtree, _ROOT, ignore_errors=True)
_DONE: dict[str, object] = {}


def need(tool: str) -> str:
    """The path of an external program, found the way the tools find it (Renode by RENODE, kicad-cli in
    KICAD_BIN or KiCad's own folder, else on PATH), or a failure that names it."""
    if tool == "renode":
        from kicad_mcp.sim.firmware import renode_exe
        try:
            return str(renode_exe())
        except FileNotFoundError as e:
            raise AssertionError(f"{e}: see the README's setup section") from None
    p = KICAD_CLI if tool == "kicad-cli" and KICAD_CLI.is_file() else shutil.which(tool)
    assert p, f"{tool} is not installed or not on PATH: see the README's setup section"
    return str(p)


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


def _fit_usb(d: Path) -> None:
    """KiCad's HRO USB-C footprint has no "PCB Edge" marker, so auto_place would keep its mouth inside
    the edge margin. The fit_edge_connector recipe: a project copy with the marker at the mouth and
    the silk past it removed (the fab would clip it), used for J1."""
    from kicad_mcp.lib.footprint_editor import fp_add_graphic, fp_delete_graphic, get_library_footprint
    from kicad_mcp.sch.schematic import set_symbol_field
    from kicad_mcp.sch.sch_project_more import copy_library_footprint
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    pro, sch = str(d / f"{NAME}.kicad_pro"), str(d / f"{NAME}.kicad_sch")
    fpn = copy_library_footprint("Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", pro, NAME)["footprint"]
    g = get_library_footprint(fpn, pro)["graphics"]
    mouth = max(x["bbox_mm"][3] for x in g if x["layer"] == "F.Fab" and x["kind"] == "line")  # pads at -y
    past = [x["index"] for x in g if x["layer"] == "F.Silkscreen" and x["bbox_mm"][3] > mouth]
    assert len(past) == 3, g   # the front line and the two side lines that run past the mouth
    for i in sorted(past, reverse=True):
        fp_delete_graphic(fpn, i, pro)
    fp_add_graphic(fpn, "text", "Dwgs.User", [[0, mouth]], text="PCB Edge", text_size_mm=0.5, project=pro)
    set_symbol_field(sch, "J1", "Footprint", fpn)
    sync_pcb_from_schematic(sch, str(d / f"{NAME}.kicad_pcb"))


def _project() -> dict:
    def build():
        from kicad_mcp.design.netlist_design import design_from_netlist
        from kicad_mcp.sch.style import set_schematic_style
        need("kicad-cli")
        r = design_from_netlist(str(_ROOT / "p"), NAME, (DATA / "board.net").read_text(encoding="utf-8"))
        d = _ROOT / "p"
        _fit_usb(d)
        set_schematic_style(str(d / f"{NAME}.kicad_sch"), STYLE)
        it = json.loads((d / "intent.json").read_text(encoding="utf-8"))
        it.update(INTENT_ADD)
        (d / "intent.json").write_text(json.dumps(it, indent=1), encoding="utf-8")
        return {"result": r, "dir": d, "sch": str(d / f"{NAME}.kicad_sch"), "pcb": str(d / f"{NAME}.kicad_pcb")}
    return _stage("schematic", build)


def _placed() -> dict:
    def build():
        from kicad_mcp.pcb.board import set_board_outline
        from kicad_mcp.pcb.layout import auto_place
        p = _project()
        set_board_outline(p["pcb"], *OUTLINE, corner_radius_mm=1.0)
        return auto_place(p["pcb"], seed=1)
    return _stage("placement", build)


def _routed() -> dict:
    def build():
        from kicad_mcp.pcb.board_repair import repair_routing
        from kicad_mcp.checks.cli_tools import run_drc
        from kicad_mcp.pcb.guided_route import route_board
        from kicad_mcp.pcb.layout import tidy_silkscreen
        from kicad_mcp.pcb.routing import add_zone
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


def _elf(out: Path, defines: tuple = ()) -> str:
    gcc = need("arm-none-eabi-gcc")
    out.mkdir(parents=True, exist_ok=True)
    elf = out / "fw.elf"
    subprocess.run([gcc, "-mcpu=cortex-m3", "-mthumb", "-Os", "-nostdlib", "-ffreestanding",
                    *(f"-D{d}" for d in defines), f"-Wl,-T,{FW / 'fw.ld'}", "-Wl,--build-id=none",
                    "-o", str(elf), str(FW / "fw.c")], check=True, capture_output=True, text=True)
    return str(elf)


def _pins_file() -> str:
    f = _ROOT / "pins.json"
    f.write_text(json.dumps(PINS), encoding="utf-8")
    return str(f)


def _run(sch: str, out: Path, defines: tuple = (), inputs: list | None = None) -> dict:
    from kicad_mcp.sim.firmware import run_firmware
    need("renode")
    return run_firmware(sch, _elf(out, defines), firmware=_pins_file(), seconds=0.5, out_dir=str(out / "renode"),
                        inputs=inputs)


def _board_sim(sch: str) -> dict:
    """What the board itself says the simulation must show, from export_renode: the LED and button
    on their wired pins, the sensor Renode models on its bus at its strap address, and the UART whose
    TX and RX reach the header."""
    from kicad_mcp.sim.firmware import export_renode
    ex = export_renode(sch, str(_ROOT / "renode_board"), firmware=_pins_file())
    assert ex["not_modelled"] == [], ex["not_modelled"]
    header = [u for u, d in ex["uart_connectors"].items() if d.get("TX") and d.get("RX")]
    assert len(header) == 1, ex["uart_connectors"]
    return {**ex, "header": header[0]}


def _behaviour(sch: str, out: Path, defines: tuple = ()) -> list[str]:
    """Run the firmware on the board with FW_INPUTS and the sensor at TEMP_C; what disagrees with
    the board's wiring, as sentences (empty: it behaves as the board is wired)."""
    ex = _board_sim(sch)
    led, btn = ex["leds"]["D1"], ex["buttons"]["SW2"]
    assert (led["pin"], led["active"], btn["pin"], btn["pressed"]) == ("PC13", "low", "PA0", "low"), (led, btn)
    u3 = next(d for d in ex["attached"] if d["ref"] == "U3")
    inputs = [{"at": 0, "part": "U3", "set": {"Temperature": TEMP_C}}] + \
        [{**x, "uart": ex["header"]} if "text" in x else x for x in FW_INPUTS]
    r = _run(sch, out, defines, inputs)
    bad = [f"Renode: {e}" for e in r["errors"]]
    con = r["uart"].get(ex["header"], "")
    elsewhere = {u: t for u, t in r["uart"].items() if u != ex["header"]}
    if "boardman e2e: hello" not in con:
        bad.append(f"no console on {ex['header']}, the UART wired to the header ({ex['uart_connectors']}); "
                   f"output went to {sorted(elsewhere) or 'no UART'}")
    if elsewhere:
        bad.append(f"output on {sorted(elsewhere)}, which no connector carries")
    if "BME280 id 0x60" not in con:
        bad.append(f"the BME280 did not answer at {hex(u3['addr'])} on {u3['bus']}")
    elif f"BME280 T {round(TEMP_C * 100)} cC" not in con:
        bad.append(f"the temperature read is not the {TEMP_C} C the sensor holds")
    if len({x["on"] for x in r["leds"] if x["led"] == "D1"}) != 2:
        bad.append(f"D1 never changes: the firmware does not drive {led['pin']}, where D1 is wired")
    if [ln for ln in con.splitlines() if ln.startswith("button")] != ["button pressed", "button released"]:
        bad.append(f"SW2's press and release on {btn['pin']} were not both read, in order")
    if "echo: ping" not in con:
        bad.append(f"text typed into {ex['header']} (the header's RX) was not read")
    return bad


def _package(pcb: str) -> dict:
    from kicad_mcp.output.fab import fab_package
    return fab_package(pcb)


def _csv(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _netlist(sch: str) -> dict[str, frozenset]:
    from kicad_mcp.sch.sch_nets import _nets
    return {n.lstrip("/"): ns for n, ns in _nets(sch).items()}


def _pad_nets(pcb: str) -> dict[tuple, str]:
    b = load(pcb)
    return {(fp.GetReference(), p.GetNumber()): p.GetNetname().lstrip("/") for fp in b.GetFootprints()
            for p in fp.Pads() if p.GetNumber()}


def _erc_errors(sch: str) -> list:
    from kicad_mcp.checks.cli_tools import run_erc
    rep = json.loads(Path(run_erc(sch)["report"]).read_text(encoding="utf-8"))
    return [(v["type"], [i["description"] for i in v["items"]]) for s in rep.get("sheets", [])
            for v in s.get("violations", []) if v.get("severity") == "error"]


# ----------------------------------------------------------------------------------------- stages
def test_01_netlist_parses_with_a_part_number_on_every_part():
    """The request is valid, and every part carries an LCSC number for assembly. Fails on a parse
    error or a part the fab would have to ask about."""
    res, errs, d = _request()
    assert errs == [], errs
    assert (len(res["parts"]), len(res["nets"])) == (30, 22), (len(res["parts"]), len(res["nets"]))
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
    request's names (no 'Net-(...)' names for a named net). A pin stacked with a listed one (USB-C's
    hidden VBUS / GND pins) is on the net too: KiCad joins them. Fails on a missing, extra, merged or
    renamed net."""
    res, _, d = _request()
    got = _netlist(_project()["sch"])
    want = {n: frozenset(tuple(q.rsplit(".", 1)) for p in pins for q in res["stacked"].get(p, [p]))
            for n, pins in res["nets"].items()}
    by_pins = {ns: n for n, ns in got.items()}
    wrong = {n: by_pins.get(ns, "not one net") for n, ns in want.items() if by_pins.get(ns) != n}
    assert not wrong, f"request net -> schematic net: {wrong}"
    extra = {n for n, ns in got.items() if len(ns) > 1 and n not in want}
    assert not extra, f"nets the request doesn't have: {sorted(extra)}"


def test_03b_rail_and_strap_voltages_are_in_range():
    """check_voltages (ngspice DC, VBUS at 5 V, +3V3 at 3.3 V from its name: the AP2112K has no
    SPICE model, so its output is taken, not computed; its dropout and heat are design checks):
    the rails and the boot straps sit in VOLTS, no pin is past its chip's supply, no part past
    its rating. The nets it can't solve are exactly NO_MODEL (and unconnected pins), so a net
    that silently drops out of the check fails here."""
    from kicad_mcp.checks.check_voltages import check_voltages
    _request()
    r = check_voltages(_project()["sch"], expect=VOLTS, rails={"VBUS": 5})
    # no fault, and the rated parts whose voltage nothing here gives are named, exactly UNSIMULATED
    assert r["status"] == "partly checked" and not r["violations"], (r["status"], r["violations"])
    dark = {(w["check"], w["part"]) for w in r["warnings"] if "can not check" in w.get("why", "")}
    assert dark == UNSIMULATED and all(part in r["why"] for _, part in UNSIMULATED), (dark, r["why"])
    assert all(lo <= r["nets"][n] <= hi for n, (lo, hi) in VOLTS.items()), {n: r["nets"].get(n) for n in VOLTS}
    unknown = {n for n in r["unknown"] if not n.startswith("unconnected-")}
    assert unknown == NO_MODEL, {"not solved, not expected": unknown - NO_MODEL, "solved now": NO_MODEL - unknown}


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
    """auto_place puts every footprint's courtyard inside the outline with none overlapping another,
    and the USB socket's mouth sits on the board edge. An edge connector may pass the edge on its
    mouth side only. Fails on a part off the board, an overlap or a mouth set back from the edge."""
    import pcbnew
    from kicad_mcp.pcb.edge_check import check_edge_connectors
    r = _placed()
    assert not r.get("overlaps_after") and not r.get("unplaced"), {k: r.get(k) for k in ("overlaps_after", "unplaced")}
    edge = check_edge_connectors(_project()["pcb"])
    assert edge["passed"] and not edge["notes"], edge
    assert [(e["ref"], e["marked"], e["set_back_mm"]) for e in edge["connectors"]] == [("J1", True, 0.0)], edge
    x, y, w, h = (v * 1e6 for v in OUTLINE)
    b = load(_project()["pcb"])
    out = []
    for fp in b.GetFootprints():
        bb = fp.GetCourtyard(pcbnew.F_CrtYd if not fp.IsFlipped() else pcbnew.B_CrtYd).BBox()
        if bb.GetWidth() == 0:
            bb = fp.GetBoundingBox(False)
        past = {"left": bb.GetLeft() < x, "top": bb.GetTop() < y, "right": bb.GetRight() > x + w,
                "bottom": bb.GetBottom() > y + h}
        mouth = next((e["faces"] for e in edge["connectors"] if e["ref"] == fp.GetReference()), None)
        if any(v and side != mouth for side, v in past.items()):
            out.append(fp.GetReference())
    assert not out, f"outside the outline: {out}"


def test_06_routing_completes_with_a_clean_drc():
    """route_board, then repair_routing, route every connection; KiCad's DRC, zones refilled,
    finds no violation and nothing unconnected. Fails on any unrouted net or DRC violation (each
    listed), with what route_board left for repair."""
    r = _routed()
    left = {k: r["route"].get(k) for k in ("failed", "drc")}
    assert r["repair"]["failed"] == [], (r["repair"]["failed"], left)
    # repair may finish a connection or trim a stub the time budget left, but must not have had to
    # rip up copper: that would mean route_board laid a short or a clearance error
    assert r["repair"]["ripped_up"] == 0, (r["repair"], left)
    d = r["drc"]
    assert (d["violations"], d["unconnected"]) == (0, 0), (d["details"][:10], left)


def test_07_board_checks_pass():
    """check_board with the design intent: every section but the drawing passes (ERC, voltages,
    design maths, stress, signals, DRC, edge connectors on the edge, copper). The drawing has its
    own stage, 07c, so a failure there doesn't hide one here. Fails with each section's failures."""
    from kicad_mcp.checks.design_check import check_board
    from kicad_mcp.checks.verdict import overall
    _routed()
    r = check_board(_project()["sch"], skip=["drawing"])
    ran = {n for n, s in r["sections"].items() if not s.get("skipped")}
    assert ran == set(_SECTIONS) - {"drawing"}, sorted(ran)   # pcb and copper too: the board has parts
    bad = {n: s["failures"] for n, s in r["sections"].items() if s["passed"] is False}
    assert not bad, bad
    assert r["not_checked"] == ["drawing: you asked to skip it"] and r["status"] == "partly checked", r["why"]
    # with the drawing passed too the board is 'passed': no section is out of a good board's reach
    rest = overall({n: v for n, v in r["sections"].items() if n != "drawing"})
    assert rest == {"status": "passed", "passed": True}, rest
    assert [n.split(":")[0] for n in r["not_applicable"]] == ["analog"] and r["not_looked_at"], r["not_applicable"]


def test_07c_schematic_drawing_is_clean():
    """The drawing section of check_board under the STYLE bar (no wire crossings, no floating caps,
    power entering at the start of the flow, no overlapping text) passes. Fails with each problem."""
    from kicad_mcp.checks.design_check import check_board
    _routed()
    r = check_board(_project()["sch"], skip=[n for n in _SECTIONS if n != "drawing"])
    assert not r["sections"]["drawing"].get("skipped"), r["sections"]["drawing"]
    assert r["sections"]["drawing"]["passed"], r["sections"]["drawing"]["failures"]


def test_07b_design_maths_are_worked_out_and_in_range():
    """check_design works out every formula in MATHS from the intent's datasheet values, over every
    corner of the parts' tolerances, and each is in range; nothing is left uncomputed ('needs'), so a
    check that silently stops running fails here. check_stress knows every capacitor's voltage
    rating (from its Voltage field) and each it can simulate sees at most its derated rating; the
    passives it can't simulate are named, exactly UNSIMULATED."""
    from kicad_mcp.checks.design_check import check_design
    from kicad_mcp.checks.stress import check_stress
    sch = _project()["sch"]
    d = check_design(sch)
    assert d["needs"] == [], d["needs"]
    assert {(f["check"], f["part"]) for f in d["findings"]} == MATHS, d["findings"]
    assert all(f["ok"] for f in d["findings"]), [f for f in d["findings"] if not f["ok"]]
    s = check_stress(sch)
    assert s["status"] == "partly checked" and all(part in s["why"] for _, part in UNSIMULATED), s
    caps = {f["part"] for f in s["findings"] if f["check"] == "cap_voltage"}
    assert caps == {f"C{i}" for i in range(1, 10)} and all(f["ok"] for f in s["findings"]), s["findings"]
    # what ngspice can't reach (each net driven only by U1 or J1, no SPICE model) is named, not skipped
    assert {(n["check"], n["part"]) for n in s["needs"]} == UNSIMULATED, s["needs"]


def test_08_firmware_pins_match_the_board():
    """The firmware's pin file (LED on PC13, I2C1 on PB6/PB7, USART1, SWD, USB) matches the
    schematic. Fails on a pin wired elsewhere or a wrong chip."""
    from kicad_mcp.sim.firmware import check_firmware_pins
    r = check_firmware_pins(_project()["sch"], _pins_file())
    assert r["passed"], r["findings"]


def test_09_firmware_runs_on_the_board_as_wired():
    """The test firmware on a Renode model built from the schematic (export_renode: the MCU, D1 and
    SW2 on the pins they are wired to, the BME280 on I2C1 at the address its SDO strap sets). With
    the simulated sensor at TEMP_C, SW2 pressed and released and a line typed into the header's RX:
    the console is on the UART whose TX and RX reach J2 and nowhere else, the sensor answers and
    the compensated temperature read is the one it holds, D1 blinks, the press and release are
    read in order, and the line is echoed. Fails naming each thing that disagrees with the wiring."""
    bad = _stage("firmware", lambda: _behaviour(_project()["sch"], _ROOT / "fw"))
    assert bad == [], bad


def test_09b_firmware_built_for_other_wiring_fails():
    """The same firmware built for a board wired differently: the LED on PC14, the button on PA1,
    the console on USART2, the sensor at 0x77. Each run fails stage 09 with the reason that names
    what was moved, so a firmware/board mismatch can't pass."""
    _stage("firmware", lambda: _behaviour(_project()["sch"], _ROOT / "fw"))
    sch = _project()["sch"]
    for define, why in (("LED_PIN=14", "D1 never changes"), ("BTN_PIN=1", "SW2's press and release"),
                        ("UART=USART2", "no console on usart1"), ("BME280_ADDR=0x77", "did not answer at 0x76")):
        bad = _behaviour(sch, _ROOT / f"fw_{define.split('=')[0]}", (define,))
        assert any(why in b for b in bad), (define, bad)


def _check_package(pcb: str) -> dict:
    """fab_package with no waiver, checked against the board itself."""
    from kicad_mcp.output.gerber_view import compare_gerbers_to_board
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
            assert (row["Comment"], row["LCSC Part #"], row["Footprint"]) == \
                (fp.GetValue(), fp.GetFieldText("LCSC"), str(fp.GetFPID().GetLibItemName())), (ref, row)
    cpl = _csv(r["cpl"])
    assert sorted(c["Designator"] for c in cpl) == sorted(fps), "CPL must place every part once"
    corr = {c["ref"]: c["by"] for c in r.get("rotation_corrections", [])}
    for c in cpl:
        fp = fps[c["Designator"]]
        cx, cy = _pad_centre(fp)
        assert abs(float(c["Mid X"]) - cx) < 1e-3 and abs(float(c["Mid Y"]) + cy) < 1e-3, (c, cx, -cy)
        # every part is on top: the board's turn plus the fab's correction for that footprint, if any
        assert c["Layer"] == "Top" and not fp.IsFlipped(), c
        want = (fp.GetOrientationDegrees() + corr.get(c["Designator"], 0)) % 360
        assert abs((float(c["Rotation"]) - want + 180) % 360 - 180) < 1e-2, (c, want)
    return {**r, "bom_rows": bom, "cpl_rows": cpl}


# KiCad 10's 3D library has no model for the HRO TYPE-C-31-M-12 (C165948, the in-stock basic USB-C
# part), though its footprint names one. Pinned so the day the library ships it, this fails and the
# pin goes.
NO_KICAD_MODEL = {"J1": "Connector_USB.3dshapes/USB_C_Receptacle_HRO_TYPE-C-31-M-12.step"}


def test_10b_every_part_has_a_3d_model():
    """check_3d_models: every footprint, the project's own USB-C copy included, has a 3D model file
    that resolves on this machine, so renders and STEP exports show bodies; the one exception is a
    part whose model KiCad's own library doesn't ship (NO_KICAD_MODEL), and that one must be named.
    Fails naming the part (and, when no model resolves at all, KiCad's 3D model library is not
    installed: see the README)."""
    from kicad_mcp.pcb.pcb_models_stackup import check_3d_models
    _routed()
    r = check_3d_models(_project()["pcb"])
    assert r["parts"] == len(load(_project()["pcb"]).GetFootprints()), r
    from kicad_mcp.pcb.pcb_models_stackup import _resolve
    lib = Path(_resolve("${KICAD10_3DMODEL_DIR}/x", _project()["pcb"])).parent   # where check_3d_models looked
    assert lib.is_dir() and not any((lib / f).exists() for f in NO_KICAD_MODEL.values()), \
        "KiCad's library has this model now (or isn't installed): update NO_KICAD_MODEL"
    assert {m["ref"]: m["why"] for m in r["missing"]}.keys() == NO_KICAD_MODEL.keys(), r["missing"]
    assert all(NO_KICAD_MODEL[m["ref"]] in m["why"].replace("\\", "/") for m in r["missing"]), r["missing"]   # Windows paths too


def test_10_order_package_is_complete_and_matches_the_board():
    """Gerbers and drill zipped, with the outline, holes and copper layer count matching the board
    (compare_gerbers_to_board); the BOM lists every part once with its value, footprint and LCSC
    number; the CPL places every part once at the middle of its pads with Y negated, on the top
    layer, turned as the board has it plus the fab's correction. Fails on any mismatch."""
    _routed()
    _stage("package", lambda: _check_package(_project()["pcb"]))


def test_11_cost_of_a_batch_adds_up():
    """Every BOM line priced from a price record (test prices, not real ones): for 10 boards the
    total is the sum of each part's quantity, over all its lines, at its price break plus the PCB
    quote, with nothing missing. Fails on a wrong sum or a line left unpriced."""
    from kicad_mcp.output.cost import estimate_cost, record_price
    pkg = _stage("package", lambda: _check_package(_project()["pcb"]))
    store = str(_ROOT / "prices.json")
    need: dict = {}   # SW1 and SW2 are one part on two lines: bought together, at one break
    for row in pkg["bom_rows"]:
        need[row["LCSC Part #"]] = need.get(row["LCSC Part #"], 0) + 10 * len(row["Designator"].split(","))
    want = 0.0
    for i, (part, n) in enumerate(need.items()):
        unit, bulk = 0.01 * (i + 1), 0.004 * (i + 1)   # not half: 20 at half price is 10 at full
        record_price(part, "lcsc", [[1, unit], [20, bulk]], "test price", store=store)
        want += n * (bulk if n >= 20 else unit)   # SW1 + SW2: 20 together, 10 a line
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
    the sensor at 0x76, while firmware built for 0x77 does. Fails on any change that doesn't arrive."""
    from kicad_mcp.pcb.board import move_footprint
    from kicad_mcp.pcb.board_repair import repair_routing
    from kicad_mcp.sch.schematic import set_symbol_field
    from kicad_mcp.sch.sch_nets import reconnect_pin
    from kicad_mcp.design.sync import sync_pcb_from_schematic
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
    assert "boardman e2e: hello" in text and "BME280: no answer" in text, (text, fw["errors"])
    fw = _run(sch, d / "fw77", ("BME280_ADDR=0x77",))     # the sensor is still there, at its new address
    text = "".join(fw["uart"].values())
    assert "BME280 id 0x60" in text, (text, fw["errors"])


def _pad_centre(fp) -> tuple[float, float]:
    """The middle of the box around a footprint's copper on F.Cu as KiCad plots it, in mm, KiCad's Y (down): where the CPL
    puts the part. Not the middle of the pads' centres, which is 1.6 mm away on a SOT-89. For parts at right angles."""
    import pcbnew
    assert fp.GetOrientationDegrees() % 90 == 0, fp.GetReference()
    copper = pcbnew.SHAPE_POLY_SET()
    fp.TransformPadsToPolySet(copper, pcbnew.F_Cu, 0, 1000, pcbnew.ERROR_INSIDE)
    box = copper.BBox()
    return (box.GetLeft() + box.GetRight()) / 2e6, (box.GetTop() + box.GetBottom()) / 2e6
