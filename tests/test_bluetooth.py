"""Nordic's radio chips, made from Nordic's own register data (modelgen/nrf), on a board and on the air (kicad_mcp/sim/chip_platforms.py, peers.py).

Unmodified Zephyr firmware runs on them: a Bluetooth gamepad on an nRF52840 and on an nRF54L15, whose clock, event wiring and encryption are built differently, and a USB mouse. What they
talk to is boardman's simulated computer, whose link layer is the same open Zephyr one. The blocks' own rules, register by register, are in modelgen/nrf/tests: a few of them
run here, one with a fault put in, all of them with modelgen/nrf/run_tests.py.

Needs Renode (RENODE), kicad-cli and arm-none-eabi-gcc. About three minutes.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import fw_boards
import kicad_mcp  # noqa: F401
from kicad_mcp.sim import bench as B
from kicad_mcp.sim import chip_platforms as CP
from kicad_mcp.sim import firmware as F
from kicad_mcp.sim import peers, renode_parts
from kicad_mcp.sim import renode_tools as T
from kicad_mcp.sim.backend_renode import Renode, _mon_path

HERE = Path(__file__).resolve().parent
ELF = HERE / "data" / "bluetooth"
PAD, PAD54, MOUSE = (str(ELF / f"{n}.elf") for n in ("pad_nrf52840", "pad_nrf54l15", "usb_mouse_nrf52840"))
PINS = {"BTN": "P0.11", "LED_G": "P0.13", "LED_R": "P0.14", "SCL": "P0.27", "SDA": "P0.26", "MCU_TX": "P0.6", "MCU_RX": "P0.8"}
RUN_TESTS = HERE.parent / "modelgen" / "nrf" / "run_tests.py"


def _board(**more) -> str:
    return fw_boards.once(json.dumps(more), lambda: fw_boards.board("MCU_Nordic:nRF52840", "nRF52840", PINS, **more))


def _usb_board() -> str:
    return _board(more={"J3": ("Connector:USB_B_Micro", "usb")}, nets={"DP": "U1.D+ J3.3", "DM": "U1.D- J3.2", "VBUS": "U1.VBUS J3.1", "GND": "J3.5"})


# ---------------------------------------------------------------------------- what is described as data
@pytest.mark.parametrize("cpu", sorted(CP.index()))
def test_what_the_index_names_is_in_the_chips_platform(cpu):
    """boardman addresses blocks by the index's names. Catches: a block renamed in the recipe and not built again, an entry for a chip whose files are not there."""
    chip, repl = CP.index()[cpu], CP.text(cpu)
    there = set(re.findall(r"^(\w+): ", repl, re.M))
    assert set(chip["ports"] + chip["uarts"] + chip["radio"] + chip["usb"]) | set(chip["buses"]) <= there
    assert not chip["adc"] or chip["adc"]["at"] in there
    assert CP.cpu_for(chip["chip"]) == cpu == F.renode_cpu(chip["chip"]) and CP.cpu_for("STM32F072CB") is None
    blocks = CP.blocks(cpu)
    assert set(re.findall(r'block: "(\w+)"', repl)) <= set(blocks)
    assert all(CP.is_real(cpu, int(a, 16)) for a in chip["blocks"]) and not CP.is_real(cpu, 0x90000000)


def test_a_bus_is_known_by_its_nets_and_a_module_by_its_chip():
    """Any pin of these chips can be any serial line, so only the nets say what a bus is; and a module has its maker's name, not Nordic's.
    Catches: two buses taken for one, a module said to have no simulator."""
    class S:
        mcu, part_names = "U1", ["nRF52840"]
        parts = {"U1": {"pins": {str(i): {"net": n} for i, n in enumerate(("IMU_SCL", "IMU_SDA", "/disp/SCK", "/disp/MOSI", "SCL", "SDA", "LED", "AUX_SDA"))}}}
    roles = {n: next(iter(r)) for n, r in renode_parts._named_roles(S).items()}
    assert {n: line for n, (_, line) in roles.items()} == {"0": "SCL", "1": "SDA", "2": "SCK", "3": "MOSI", "4": "SCL", "5": "SDA", "7": "SDA"}
    assert roles["0"][0] == roles["1"][0] and roles["4"][0] == roles["5"][0] and len({b for b, _ in roles.values()}) == 4
    sch = fw_boards.board("RF_Module:MDBT50Q-1MV2", "MDBT50Q-1MV2", {"BTN": "P0.11", "LED_G": "P0.13"})
    assert F.export_renode(sch, str(Path(sch).parent / "sim"))["cpu"] == "nrf52840"


def test_a_line_of_the_simulated_computer_becomes_an_answer():
    """Catches: a report's bytes put under the wrong names, a lost link still said to be there, a reason given as a bare number."""
    host = peers.HidHost()
    host.add("10 FOUND R:00 -40 Pad\n20 CONNECTED 30000 0 400\n30 ENCRYPTED 2 16\n31 PAIRED bonded\n40 MAP 05010905a1018501050919012902150025017501950281029506810 3c0\n".replace("0 3", "03"))
    host.add("50 IN 1 00\n60 IN 1 02\n70 IN 1 02\n80 DISCONNECTED 8\n90 junk\nno time here\n")
    out = host.out
    assert [r["fields"] for r in out["reports"]] == [{"Button 1": 0, "Button 2": 0}, {"Button 1": 0, "Button 2": 1}] and out["reports_total"] == 3
    assert out["device"]["name"] == "Pad" and out["interval_ms"] == 30 and out["paired"] and not out["connected"] and not out["encrypted"]
    assert out["errors"] == ["0.000 s: disconnected: nothing heard for the supervision timeout"]
    assert "heard no device" in peers.HidHost().end()["errors"][0]


# ---------------------------------------------------------------------------- a board
def test_a_button_goes_over_the_air_and_rumble_comes_back():
    """The whole way: switch, pin, firmware, link layer, radio, air, the other chip, and back. 30 of 100 packets are lost in the last part.
    Catches: anything wrong in timing, encryption, pairing or acknowledgement, each of which ends the link or never makes one."""
    r = F.run_firmware(_board(), PAD, seconds=3.7, peer="ble_hid_host", inputs=[
        {"at": 2.3, "press": "SW1"}, {"at": 2.5, "release": "SW1"}, {"at": 2.6, "peer": "out 2 5014"}, {"at": 2.8, "air": 30}, {"at": 2.9, "press": "SW1"}])
    p = r["peer"]
    assert (p["connected"], p["encrypted"], p["paired"], p["errors"], r["errors"]) == (True, True, True, [], [])
    pressed = [(x["t"], x["fields"]["Button 1"]) for x in p["reports"]]
    assert [b for _, b in pressed][-3:] == [1, 0, 1]
    assert 2.3 < pressed[-3][0] < 2.37 and 2.5 < pressed[-2][0] < 2.57 and pressed[-1][0] > 2.9      # within two connection intervals of 30 ms
    assert p["sent"][0]["error"] == 0 and re.search(r"output report: rumble 80 20", r["uart"]["uart0"])


def test_the_same_run_is_the_same_every_time():
    """Two processors on one air, run in turns. Catches: threads racing (each program resets its chip once, at its start), an address or a key out of the
    host's own random numbers."""
    got = [F.run_firmware(_board(), PAD, seconds=1.0, peer="ble_hid_host", out_dir=str(fw_boards.DIR / f"same{i}")) for i in range(2)]
    assert got[0]["peer"]["log"] == got[1]["peer"]["log"] and len(got[0]["peer"]["log"]) >= 4


def test_any_program_can_be_the_second_device():
    """Two gamepads beside each other: nothing to say to each other, but both run. Catches: a second device of another chip on the wrong serial port or speed."""
    r = F.run_firmware(_board(), PAD, seconds=1.3, peer=f"{PAD54} on nRF54L15")
    assert "advertising" in r["uart"]["uart0"] and "advertising" in r["peer"]["uart"]["uart20"] and not r["errors"]


def test_what_has_no_radio_says_so():
    """Catches: a peer silently left out, or a run that fails deep inside Renode instead of before it."""
    stm = fw_boards.board("MCU_ST_STM32F0:STM32F072CBTx", "STM32F072CBT6", {"BTN": "PB0", "LED_G": "PB1"})
    for sch, peer, inputs, why in ((stm, "ble_hid_host", [], "no simulated radio"), (_board(), "phone", [], "ble_hid_host"), (_board(), f"{PAD} on STM32F072", [], "no simulated radio"),
                                   (_board(), None, [{"at": 0.1, "peer": "off"}], "no second device"), (_board(), "ble_hid_host", [{"at": 0.1, "air": 101}], "percent"),
                                   (_board(), "ble_hid_host", [{"at": 0.1, "cable": False}], "no simulated USB host")):
        with pytest.raises(ValueError, match=why):
            F.run_firmware(sch, PAD, seconds=0.2, peer=peer, inputs=inputs)


def test_two_chips_that_differ_talk_in_a_session():
    """An nRF54L15's radio is driven by other links, clocks and an encryption block of another kind. Catches: a rule of the nRF52840 written into the shared models or the air."""
    i = T.renode_open(machines={"pad": {"elf": PAD54, "platform": "nRF54L15"}, "host": {"elf": str(peers.FOLDER / "ble_hid_host.elf"), "platform": "nrf52840"}},
                      links=[{"type": "ble", "ends": ["pad.radio", "host.radio"]}])["id"]
    try:
        r = T.renode_run(i, 4.0, until=["uart:uart0:READY"], machine="host")
        assert "READY" in json.dumps(r), r
        radio = T.renode_peripheral(i, "radio", machine="pad")["registers"]
        assert radio["CRCPOLY"] == "0x0000065b" and "EVENTS_READY" in radio and "TASKS_TXEN" not in radio      # by the names of the chip's data file
        said = json.dumps(T.renode_run(i, 0.3, machine="host"))
        assert re.search(r"\d+ IN 1 [0-9a-f]{4}", said), said[-500:]
    finally:
        T.renode_close(i)


# ---------------------------------------------------------------------------- the bench, the circuit
def test_the_bench_reads_the_pins_and_the_air():
    """Catches: pins read from an STM32's registers, which these chips haven't got; a speed other than the chip's own, at which its radio code comes too late."""
    b = B.make_bench(_board(), PAD, peer="ble_hid_host", mips=5)
    try:
        assert b.mips == CP.index()["nrf52840"]["mips"]
        b.run(2.3)
        s = b.state()
        assert s["peer"]["ready"] and s["pins"]["P0.11"]["level"] == 1 and s["pins"]["P0.11"]["pull"] == "up"
        b.set("SW1", True)
        b.run(0.1)
        assert b.state()["peer"]["report"]["fields"]["Button 1"] == 1 and b.state()["pins"]["P0.11"]["level"] == 0
        b.peer_say("out 2 50ff")
        b.run(1.2)                          # the firmware prints once a second
        assert "rumble 80 255" in b.uart_text["uart0"] and not b.errors
        assert list(b.uart_text) == ["uart0", "uart1"]          # the computer's own port isn't the board's
        with pytest.raises(ValueError, match="cable"):
            b.cable(True)
    finally:
        b.close()


@pytest.mark.parametrize("engine", ["exact", "live"])
def test_a_switch_of_the_real_circuit_reaches_the_other_side(engine):
    """The switch is one of the simulated circuit, against the chip's own pull-up. Catches: a pin name with a dot refused by ngspice, the circuit's volts never given to these chips."""
    from kicad_mcp.sim import cosim_tools as C
    r = C.cosimulate(path=_board(), elf=PAD, engine=engine, peer="ble_hid_host", run_s=0.05, watch=["BTN"])
    try:
        r = C.cosimulate(id=r["id"], set={"SW1": True}, bounce_ms=2, run_s=0.12)
        assert r["volts"]["BTN"]["max"] > 3 and r["volts"]["BTN"]["last"] < 0.1, r
        assert r["reports"][-1]["bytes"].split()[8] == "01", r
    finally:
        C.cosimulate(id=r.get("id") or next(iter(C._OPEN)), close=True)


# ---------------------------------------------------------------------------- USB, wires
def test_a_usb_mouse_and_its_cable():
    """Zephyr's USB stack on the model of the chip's USB block. Catches: the host starting without the 5 V, a cable pulled that the firmware never hears of."""
    r = F.run_firmware(_usb_board(), MOUSE, seconds=1.4, inputs=[{"at": 0.6, "press": "SW1"}, {"at": 0.7, "release": "SW1"}, {"at": 0.9, "cable": False}])
    u = r["usb"]
    assert u["device"]["pid"] == "0007" and u["interfaces"] == ["HID"] and not u["errors"]
    assert [x["fields"]["Button 1"] for x in u["reports"]][-2:] == [1, 0] and 0.63 < u["reports"][-2]["t"] < 0.64        # the firmware waits 30 ms for the contact to settle
    assert not u["configured"]
    r = F.run_firmware(_usb_board(), MOUSE, seconds=0.8, inputs=[{"at": 0, "cable": False}, {"at": 0.5, "cable": True}])
    assert r["usb"]["configured"] and "USB" not in json.dumps(r["errors"])


def test_a_part_answers_on_the_pins_it_is_wired_to():
    """The firmware chooses the pins of a bus. Catches: a temperature sensor that answers whatever pins the firmware took, where the real one would be silent."""
    ex = F.export_renode(_board(), out_dir=str(fw_boards.DIR / "wires"))
    assert "U2" in [a["ref"] for a in ex["attached"]], ex["not_modelled"]
    folder = Path(ex["repl"]).parent
    r = Renode(log=folder / "renode.log")
    try:
        for c in ex["includes"]:
            r.cmd(f"include {_mon_path(c)}", 120)
        r.cmd('mach create "b"')
        r.cmd(f"machine LoadPlatformDescription {_mon_path(ex['repl'])}", 60)
        twim = CP.blocks("nrf52840")["TWIM0"]
        base = int(str(twim["base"]), 0) if "base" in twim else 0x40003000

        def put(offset, value):
            r.cmd(f"sysbus WriteDoubleWord {base + offset:#x} {value:#x}")

        def nacks(scl, sda):
            put(0x500, 0)                                   # ENABLE
            put(0x508, scl), put(0x50C, sda)                # PSEL.SCL, PSEL.SDA
            put(0x524, 0x06400000), put(0x588, 0x48), put(0x500, 6)
            put(0x124, 0), put(0x4C4, 7)                    # EVENTS_ERROR, ERRORSRC
            put(0x544, 0x20000000), put(0x548, 1), put(0x008, 1)        # TXD.PTR, TXD.MAXCNT, TASKS_STARTTX
            r.cmd('emulation RunFor "0.001"')
            return int(r.cmd(f"sysbus ReadDoubleWord {base + 0x4C4:#x}").split()[-1], 0) & 2
        r.cmd("cpu IsHalted true")
        assert not nacks(27, 26)
        assert nacks(26, 27) and nacks(4, 5)
    finally:
        r.close()


# ---------------------------------------------------------------------------- the blocks' own rules
@pytest.mark.parametrize("name", ["timer", "ecb", "radio_tx", "twim"])
def test_the_manuals_rules_hold(name, tmp_path):
    """Tests written from Nordic's manual by someone who hadn't seen the models. Catches: a model that drifts from the chip."""
    r = subprocess.run([sys.executable, "-I", str(RUN_TESTS), name, f"work={tmp_path}"], capture_output=True, text=True, timeout=250)
    assert r.returncode == 0 and re.search(r"^[1-9]\d* passed, 0 failed", r.stdout, re.M), r.stdout[-2000:] + r.stderr[-1000:]


def _parts():
    sys.path.insert(0, str(RUN_TESTS.parents[1] / "gen"))
    import parts
    return parts


@pytest.mark.parametrize("cpu", sorted(CP.index()))
def test_a_chip_is_the_same_wherever_its_parts_are(cpu, tmp_path):
    """Nothing is left out, whichever parts stay in the main file. Catches: a block or its registers lost on the way out or back, a part named after nothing."""
    P = _parts()
    path, data = tmp_path / f"{cpu}.repl", tmp_path / f"{cpu}.json"
    want, regs = sorted(t for *_, t in P.entries(CP.text(cpu)) if not t.startswith("//") or ": " in t), P.registers(CP.FOLDER / data.name)
    assert regs["blocks"] == CP.blocks(cpu)
    main = P.names(CP.source(cpu).read_text(encoding="utf-8"))
    assert main == [] and {"radio", "timer", "ecb", "pins"} <= set(P.names(CP.text(cpu)))         # as shipped: every part has a file of its own
    for inside in ("all", ("ecb", "ccmaar"), ()):
        out = P.write(path, P.whole(path) if path.exists() else CP.text(cpu), inside)
        P.write_registers(data, regs)
        assert P.registers(data) == regs and {p.stem for p in (tmp_path / cpu).glob("*.repl")} == set(out)
        assert P.names(path.read_text(encoding="utf-8")) == (P.names(CP.text(cpu)) if inside == "all" else sorted(inside))
        assert set(want) <= {t for *_, t in P.entries(P.whole(path))}
    assert json.loads(data.read_text(encoding="utf-8"))["blocks"] == {}
    with pytest.raises(ValueError, match="no part saadcc"):
        P.split(CP.text(cpu), cpu, ("saadcc",))


def test_a_chip_runs_the_same_wherever_its_parts_are(tmp_path):
    """The same firmware on the chip in one file, and with encryption inside and the rest outside. Catches: a part that can't find another across files."""
    said = []
    for inside in ("all", "ecb,ccmaar"):
        r = subprocess.run([sys.executable, "-I", str(RUN_TESTS), "ppi", "-v", f"work={tmp_path / inside[:3]}", f"inside={inside}"], capture_output=True, text=True, timeout=250)
        said.append(r.stdout)
    assert said[0] == said[1] and re.search(r"^[1-9]\d* passed, 0 failed", said[0], re.M), said[0][-2000:] + said[1][-2000:] + r.stderr[-1000:]


def test_a_planted_fault_is_seen(tmp_path):
    """Catches: tests that check nothing. The whole list of faults: modelgen/nrf/run_tests.py faults."""
    f = json.loads((RUN_TESTS.parent / "faults.json").read_text(encoding="utf-8"))[0]
    r = subprocess.run([sys.executable, "-I", str(RUN_TESTS), f["test"], f"work={tmp_path}", f"plant={f['file']}:{f['old']}=>{f['new']}"], capture_output=True, text=True, timeout=250)
    assert r.returncode == 1 and re.search(r"^[1-9]\d* passed, [1-9]\d* failed", r.stdout, re.M), r.stdout[-2000:] + r.stderr[-1000:]


def teardown_module():
    fw_boards.clean()
