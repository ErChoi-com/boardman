"""Firmware run on the board as drawn does what Renode's own tests say it does on the real board:
the same UART lines, the same LED blinks, and a sensor answering only at the address its strap
pins give it on the schematic.

run_firmware builds the Renode machine from the schematic (CPU file from the MCU's part number,
LEDs with polarity, bus parts at their strap address) and runs a real ELF in it. Expected outputs
are copied from Renode 1.17.1's robot tests for the same ELFs (strong reference, cited per case):
a board-builder bug shows as firmware that prints, blinks or reads differently from them.
The ELFs are untrusted downloads and are only ever executed inside Renode.
"""
from __future__ import annotations

import hashlib
import os
import re
import urllib.request
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import firmware as F
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project

# Renode comes from the RENODE env var or PATH, as in the server. The test ELFs are Renode's own,
# fetched once from Antmicro's server into ELF_DIR; each name carries its size and SHA-1, checked on download.
ELF_DIR = Path(os.environ.get("KICAD_MCP_ELF_DIR", Path.home() / ".kicad-mcp" / "elf"))
ELF_URL = "https://dl.antmicro.com/projects/renode/"
ELF_FILES = (
    "96b_neonkey--zephyr-hello_world.elf-s_501484-9ae96ed2a646347a7642504654956afa75923832",
    "b_l072z_lrwan1--zephyr-blinky.elf-s_395652-4d2c6106335435629d3611d2a732e37ca9f17eeb",
    "nucleo_h753zi--zephyr-ina228.elf-s_759988-169383ab8780027b435f6d7ed4289188247949da",
)
ELF_NAME = re.compile(r".*-s_(\d+)-([0-9a-f]{40})$")

# tests/peripherals/ArrayMemory.robot: 96b_neonkey hello_world, "Wait For Line On Uart  Hello World!"
NEONKEY = "96b_neonkey--zephyr-hello_world.elf-*"
HELLO = "Hello World!"
# tests/unit-tests/precise-pause.robot: b_l072z_lrwan1 blinky, LED on PA5; on at 0.000115 s,
# off at 1.000157 s, then blinking 1 s on / 1 s off
BLINKY = "b_l072z_lrwan1--zephyr-blinky.elf-*"
BLINK_FIRST_ON_S, BLINK_HALF_PERIOD_S = 0.000115, 1.0
BLINK_TOL_S = 0.001                     # the robot's times are to the 0.0001 s quantum, plus slack
BLINK_RUN_S = 3.5
# tests/peripherals/INA228.robot: nucleo_h753zi ina228 on i2c1 0x40, usart3; before any samples
# are fed, Check Environment with every value 0 (tolerances as the robot gives them)
INA228_ELF = "nucleo_h753zi--zephyr-ina228.elf-*"
BOOT = re.compile(r".* Booting Zephyr OS build .*")
INA228_LINE = re.compile(r"Shunt: (-?\d+\.\d+) \[V\] -- Bus: (-?\d+\.\d+) \[V\] -- Current: (-?\d+\.\d+) \[A\] -- "
                         r"Power: (-?\d+\.\d+) \[W\] -- Temp: (-?\d+\.\d+) \[C\] -- Energy: (-?\d+\.\d+) \[J\] -- "
                         r"Charge: (-?\d+\.\d+) \[C\]")
INA228_ZERO = (0.0,) * 7
INA228_TOL = (0.01, 0.1, 0.1, 1.0, 0.1, 10.0, 0.1)
NOT_READY = "Device ina228@40 is not ready."      # Zephyr's sample when the part does not answer
SENSOR_RUN_S = 2.0
# the nucleo_h753zi devicetree's pins for the two buses the sample uses
H753_OVERLAY = """&usart3 { pinctrl-0 = <&usart3_tx_pd8 &usart3_rx_pd9>; status = "okay"; };
&i2c1 { pinctrl-0 = <&i2c1_scl_pb8 &i2c1_sda_pb9>; status = "okay";
        ina228: ina228@40 { compatible = "ti,ina228"; reg = <0x40>; }; };
"""
_n = [0]


def _fetch(name):
    size, sha = ELF_NAME.match(name).groups()
    data = urllib.request.urlopen(ELF_URL + name).read()
    assert len(data) == int(size) and hashlib.sha1(data).hexdigest() == sha, f"{name}: size or SHA-1 mismatch"
    ELF_DIR.mkdir(parents=True, exist_ok=True)
    (ELF_DIR / name).write_bytes(data)


def _elf(pattern):
    for name in ELF_FILES:
        if Path(name).match(pattern) and not (ELF_DIR / name).exists():
            _fetch(name)
    hits = sorted(ELF_DIR.glob(pattern))
    assert len(hits) == 1, f"want one ELF {pattern} under {ELF_DIR}, found {hits}"
    return str(hits[0])


def _project(work, stem):
    _n[0] += 1
    return create_project(str(work / f"{stem}{_n[0]}"), stem)["schematic"]


def _uart_to_connector(sch, tx, rx, at):
    SC.add_symbol(sch, "Connector_Generic:Conn_01x03", *at, ref="J1", value="UART",
                  footprint="Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical")
    for pin, net in ((tx, "UART_TX"), (rx, "UART_RX"), ("J1.1", "UART_TX"), ("J1.2", "UART_RX")):
        SC.label_pin(sch, pin, net)
    SC.connect_power(sch, "J1.3", "GND")


def _neonkey_board(work):
    """STM32F411CEUx with USART1 (PA9 / PA10) on a header, as on 96Boards Neonkey."""
    sch = _project(work, "hello")
    SC.add_symbol(sch, "MCU_ST_STM32F4:STM32F411CEUx", 100, 100, ref="U1", value="STM32F411CEUx",
                  footprint="Package_DFN_QFN:QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm")
    _uart_to_connector(sch, "U1.30", "U1.31", (160, 60))
    return sch


def _neonkey_with_lm75b(work):
    """The Neonkey board plus an LM75B (TI's, as KiCad's symbol: no Renode class, modelled from TI's
    LM75 table) on I2C1
    (PB6 SCL / PB7 SDA, 4k7 pull-ups), A0-A2 on GND (0x48)."""
    sch = _neonkey_board(work)
    SC.add_symbol(sch, "Sensor_Temperature:LM75B", 160, 130, ref="U2", value="LM75B",
                  footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    for pin, net in (("U1.42", "SCL"), ("U1.43", "SDA"), ("U2.2", "SCL"), ("U2.1", "SDA")):
        SC.label_pin(sch, pin, net)
    for i, net in enumerate(("SCL", "SDA")):
        SC.add_symbol(sch, "Device:R", 200 + 15 * i, 110, ref=f"R{i + 1}", value="4k7",
                      footprint="Resistor_SMD:R_0603_1608Metric")
        SC.label_pin(sch, f"R{i + 1}.1", net)
        SC.connect_power(sch, f"R{i + 1}.2", "+3V3")
    SC.connect_power(sch, "U2.8", "+3V3")
    for p in ("4", "5", "6", "7"):
        SC.connect_power(sch, f"U2.{p}", "GND")
    return sch


def _blinky_board(work, active):
    """STM32L072CZTx, LED D1 on PA5 through R1: anode on the pin (active high, as on
    B-L072Z-LRWAN1) or cathode on the pin and anode to +3V3 (active low)."""
    sch = _project(work, "blink")
    SC.add_symbol(sch, "MCU_ST_STM32L0:STM32L072CZTx", 100, 100, ref="U1", value="STM32L072CZTx",
                  footprint="Package_QFP:LQFP-48_7x7mm_P0.5mm")
    SC.add_symbol(sch, "Device:R", 160, 60, ref="R1", value="1k", footprint="Resistor_SMD:R_0603_1608Metric")
    SC.add_symbol(sch, "Device:LED", 180, 60, ref="D1", value="LED", footprint="LED_SMD:LED_0603_1608Metric")
    SC.label_pin(sch, "U1.15", "LED")
    SC.label_pin(sch, "R1.1", "LED")
    SC.label_pin(sch, "R1.2", "LED_R")
    pin_side, rail_side, rail = ("D1.2", "D1.1", "GND") if active == "high" else ("D1.1", "D1.2", "+3V3")
    SC.label_pin(sch, pin_side, "LED_R")            # D1.1 = K, D1.2 = A
    SC.connect_power(sch, rail_side, rail)
    return sch


def _ina228_board(work, a0="GND", a1="GND"):
    """STM32H753ZITx with an INA228 on I2C1 (PB8 SCL / PB9 SDA, 4k7 pull-ups), its A0 / A1 straps
    on the given rails (both GND: 0x40, SLYS021A Table 7-2), USART3 (PD8 / PD9) on a header, as on
    NUCLEO-H753ZI with the sensor Renode's INA228 test attaches."""
    sch = _project(work, "ina")
    SC.add_symbol(sch, "MCU_ST_STM32H7:STM32H753ZITx", 100, 100, ref="U1", value="STM32H753ZITx",
                  footprint="Package_QFP:LQFP-144_20x20mm_P0.5mm")
    SC.add_symbol(sch, "Sensor_Energy:INA228", 200, 100, ref="U2", value="INA228",
                  footprint="Package_SO:TSSOP-10_3x3mm_P0.5mm")
    for pin, net in (("U1.139", "SCL"), ("U1.140", "SDA"), ("U2.5", "SCL"), ("U2.4", "SDA")):
        SC.label_pin(sch, pin, net)
    for i, net in enumerate(("SCL", "SDA")):
        SC.add_symbol(sch, "Device:R", 230 + 15 * i, 60, ref=f"R{i + 1}", value="4k7",
                      footprint="Resistor_SMD:R_0603_1608Metric")
        SC.label_pin(sch, f"R{i + 1}.1", net)
        SC.connect_power(sch, f"R{i + 1}.2", "+3V3")
    SC.connect_power(sch, "U2.6", "+3V3")
    SC.connect_power(sch, "U2.7", "GND")
    SC.connect_power(sch, "U2.2", a0)
    SC.connect_power(sch, "U2.1", a1)
    _uart_to_connector(sch, "U1.77", "U1.78", (160, 160))
    fw = Path(sch).parent / "board.overlay"
    fw.write_text(H753_OVERLAY, encoding="utf-8")
    return sch, str(fw)


def _lines(text):
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


# ---------------------------------------------------------------------------- tests
def test_a_run_removes_only_its_own_old_results(work):
    """Mistake caught: every *.txt in out_dir was deleted, so a user who gave the project folder lost
    their notes. Results of an earlier run must still go, or a failed run would show them as its own.
    No Renode needed: the start is made to fail right after the clean-up."""
    sch, out = _neonkey_board(work), work / "mine"
    out.mkdir()
    old = ("uart_usart1.txt", "leds.txt", "events.txt", "ran.txt", "usb.json")
    for n in ("notes.txt", "BOM.txt", *old):
        (out / n).write_text("x", encoding="utf-8")
    elf = work / "any.elf"
    elf.write_bytes(b"")
    real, F.renode_exe = F.renode_exe, lambda: work / "no-renode-here"
    try:
        F.run_firmware(sch, str(elf), seconds=0.1, out_dir=str(out))
    except Exception:  # noqa: BLE001 - whichever way the missing program shows
        pass
    else:
        raise AssertionError("ran without Renode")
    finally:
        F.renode_exe = real
    left = {f.name for f in out.iterdir()}
    assert {"notes.txt", "BOM.txt"} <= left and not left & set(old), left


def test_hello_world_prints_its_banner(work):
    """Neonkey's Zephyr hello_world on an STM32F411 board prints the robot's line on USART1.
    Catches: the ELF not loaded, the wrong CPU file (no usart1 where Zephyr writes), the UART
    output not captured or cut, Renode run for no virtual time."""
    out = F.run_firmware(_neonkey_board(work), _elf(NEONKEY), seconds=1.0)
    assert out["errors"] == [], out
    lines = _lines(out["uart"].get("usart1", ""))
    assert any(ln.startswith(HELLO) for ln in lines), out
    assert out["ran_seconds"] >= 1.0, out


def test_blinky_led_blinks_as_on_the_real_board(work):
    """B-L072Z-LRWAN1 blinky on an STM32L072 with the LED on PA5: on once it has started up, then toggling
    every second (precise-pause.robot, where a processor of 100 million instructions a second whatever its clock starts up in
    0.115 ms; this chip starts at 2.1 MHz and takes some ms); drawn active low, the LED shows the complement.
    Catches: the LED on another port or pin (no transitions), polarity ignored (on/off swapped),
    LED states captured in host time instead of virtual time."""
    def run(active):
        return F.run_firmware(_blinky_board(work, active), _elf(BLINKY), seconds=BLINK_RUN_S)

    def holds(active, out):
        assert out["errors"] == [], out
        ts = [t for t in out["leds"] if t["led"] == "D1"]
        n = int(BLINK_RUN_S / BLINK_HALF_PERIOD_S) + 1
        assert len(ts) == n, out
        first_on = active == "high"
        assert [t["on"] for t in ts] == [first_on if i % 2 == 0 else not first_on for i in range(n)], ts
        assert BLINK_FIRST_ON_S < ts[0]["t"] < 50 * BLINK_FIRST_ON_S, ts
        for a, b in zip(ts, ts[1:]):
            assert abs(b["t"] - a["t"] - BLINK_HALF_PERIOD_S) <= BLINK_TOL_S, ts

    for active in ("high", "low"):
        holds(active, run(active))


def test_ina228_found_at_its_strapped_address_reads_like_the_robot(work):
    """nucleo_h753zi ina228 sample on an STM32H753 board with the INA228 drawn on I2C1, both
    straps on GND: boots and prints the robot's reading line, every value 0 within its
    tolerance. Catches: the part not attached (no reading line), attached to the wrong controller
    or address (the sample says not ready), the STM32H753 CPU file missing."""
    sch, fw = _ina228_board(work)
    out = F.run_firmware(sch, _elf(INA228_ELF), firmware=fw, seconds=SENSOR_RUN_S)
    assert out["errors"] == [] and out["not_modelled"] == [], out
    lines = _lines(out["uart"].get("usart3", ""))
    assert any(BOOT.fullmatch(ln) for ln in lines), out
    got = [INA228_LINE.fullmatch(ln) for ln in lines]
    got = [m for m in got if m]
    assert got and NOT_READY not in lines, out
    for m in got:
        vals = tuple(float(v) for v in m.groups())
        assert all(abs(v - w) <= tol for v, w, tol in zip(vals, INA228_ZERO, INA228_TOL)), (vals, out)


def test_ina228_strapped_elsewhere_is_not_found(work):
    """The same board with A0 on +3V3: the INA228 is at 0x41 while the firmware asks 0x40, so the
    sample reports it not ready and prints no reading. Catches: the strap level ignored (part
    always put at the base address), or the firmware's address used instead of the board's; the
    part must still be attached, so a part left off the bus does not pass for a wrong address."""
    sch, fw = _ina228_board(work, a0="+3V3")
    out = F.run_firmware(sch, _elf(INA228_ELF), firmware=fw, seconds=SENSOR_RUN_S)
    assert out["not_modelled"] == [], out             # on the bus, just at another address
    lines = _lines(out["uart"].get("usart3", ""))
    assert NOT_READY in lines, out
    assert not any(INA228_LINE.fullmatch(ln) for ln in lines), out


def test_a_part_from_a_register_table_runs_with_the_firmware(work):
    """hello_world on the Neonkey board with an LM75B on I2C1: run.resc includes the LM75B model
    generated from its register table before loading the board, so Renode loads the board, runs
    the ELF and prints the robot's line with no errors. Catches: run_firmware's script not
    including the generated model (Renode then rejects the board: an error and no output), the
    part left out of the simulation (listed as not modelled)."""
    pins = work / "pins.json"           # Zephyr runs this board at 84 MHz; a clock that nothing tells would be in not_modelled
    pins.write_text('{"mcu": "STM32F411CEUx", "sysclk_hz": 84000000, "pins": {}}', encoding="utf-8")
    out = F.run_firmware(_neonkey_with_lm75b(work), _elf(NEONKEY), str(pins), seconds=1.0)
    assert out["errors"] == [] and out["not_modelled"] == [], out
    assert any(ln.startswith(HELLO) for ln in _lines(out["uart"].get("usart1", ""))), out
    run = (Path(out["dir"]) / "run.resc").read_text(encoding="utf-8").splitlines()
    named = ", ".join(str(ord(c)) for c in "/LM75Stub.cs")         # paths go to Renode as characters' numbers
    inc = [i for i, ln in enumerate(run) if named in ln]
    assert inc and inc[0] < next(i for i, ln in enumerate(run) if ln.startswith("mach create")), run
    assert "U2: I2C.LM75Stub @ i2c1 0x48" in (Path(out["dir"]) / "board.repl").read_text(encoding="utf-8")


def test_run_firmware_names_how_to_find_renode(work):
    """With no RENODE setting and no renode on PATH the tool says how to point it at Renode.
    Catches: a hard-coded install path, or a bare 'file not found' from the subprocess."""
    saved = {k: os.environ.get(k) for k in ("RENODE", "PATH")}
    os.environ.pop("RENODE", None)
    os.environ["PATH"] = ""
    try:
        F.run_firmware(_neonkey_board(work), _elf(NEONKEY), seconds=1.0)
    except FileNotFoundError as e:
        assert "RENODE" in str(e), e
    else:
        raise AssertionError("ran without knowing where Renode is")
    finally:
        os.environ.update({k: v for k, v in saved.items() if v is not None})


def test_run_inputs_are_checked_against_the_board_and_sent_in_time_order(work):
    """run_firmware's inputs become Renode monitor commands at their virtual time: a part's
    property set on the model at its bus path, a button pressed on its GPIO port, text typed one
    byte at a time; and export_renode names the UART whose TX and RX reach the header. Each kind of
    mistake (a part or button the board doesn't have, a time outside the run, two actions in one
    input, a stray key, a non-number) is refused before Renode runs. Catches: a typo that would
    only show as a silent Renode error, inputs sent out of order, the INA228 put at another path,
    the console UART taken from the firmware instead of the wiring."""
    sch, fw = _ina228_board(work)
    ex = F.export_renode(sch, str(work / "ina_sim"), firmware=fw)
    assert [(d["ref"], d["path"]) for d in ex["attached"]] == [("U2", "sysbus.i2c1.U2")], ex["attached"]
    assert ex["uart_connectors"] == {"usart3": {"TX": ["J1.1"], "RX": ["J1.2"]}}, ex["uart_connectors"]
    ex["buttons"] = {"SW1": {"port": "gpioPortC", "pin": "PC13"}}
    got = F._inputs([{"at": 0.5, "uart": "usart3", "text": "ab"}, {"at": 0.1, "press": "SW1"},
                     {"at": 0.1, "part": "U2", "set": {"Temperature": 25, "BusVoltage": 3.25}},
                     {"at": 0, "release": "SW1"}], ex, 1.0)
    assert got == [(0.0, ["sysbus.gpioPortC.SW1 Release"]), (0.1, ["sysbus.gpioPortC.SW1 Press"]),
                   (0.1, ["sysbus.i2c1.U2 Temperature 25", "sysbus.i2c1.U2 BusVoltage 3.25"]),
                   (0.5, ["sysbus.usart3 WriteChar 97", "sysbus.usart3 WriteChar 98"])], got
    assert F._inputs(None, ex, 1.0) == []
    for bad, says in (({"at": 0, "press": "SW9"}, "not a button"), ({"at": 1.0, "press": "SW1"}, "at must be"),
                      ({"at": -0.1, "press": "SW1"}, "at must be"), ({"at": True, "press": "SW1"}, "at must be"),
                      ({"press": "SW1"}, "give {at"), ({"at": 0, "press": "SW1", "release": "SW1"}, "one of"),
                      ({"at": 0}, "one of"), ({"at": 0, "press": "SW1", "x": 1}, "unknown key"),
                      ({"at": 0, "uart": "usart3; quit", "text": "a"}, "not a UART"),
                      ({"at": 0, "uart": "usart9", "text": "a"}, "not a UART"), ({"at": 0, "uart": "sysbus", "text": "a"}, "not a UART"), ({"at": 0, "uart": "usart3"}, "text"),
                      ({"at": 0, "part": "U7", "set": {"T": 1}}, "not a part"), ({"at": 0, "part": "U2", "set": {}}, "set"),
                      ({"at": 0, "part": "U2", "set": {"T x": 1}}, "property"),
                      ({"at": 0, "part": "U2", "set": {"T": "1"}}, "a number"),
                      ({"at": 0, "part": "U2", "set": {"T": float("nan")}}, "a number")):
        try:
            F._inputs([bad], ex, 1.0)
        except ValueError as e:
            assert says in str(e), (bad, e)
        else:
            raise AssertionError(f"accepted {bad}")
    try:
        F._inputs({"at": 0}, ex, 1.0)
    except TypeError:
        pass
    else:
        raise AssertionError("accepted inputs that are not a list")
