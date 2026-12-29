"""From a schematic to running firmware: create(firmware=...) starts a project, run_firmware compiles it with the real compiler, checks
its pins and runs it in the real simulator, for each chip that the tool says it covers.

What the program must do follows from the board as drawn (tests/fw_boards.py) and from main.c: say its name, list the LM75B at 0x48,
turn both LEDs over every 250 ms, tell of the button, send back what is typed. The simulators don't look at a pin's alternate function
or a UART's rate, so those are read back from the registers and compared with the reference manuals' numbers.
Needs arm-none-eabi-gcc, avr-gcc, Renode, Node.js with fwsim's packages, CMake, Ninja and the Pico SDK; ST's files come from GitHub.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
import fw_boards as B
from kicad_mcp import app
from kicad_mcp.sim import fw_chips, fwsim
from kicad_mcp.sim.firmware import check_firmware_pins, run_firmware
from kicad_mcp.sim.fw_create import create_firmware
from plain_answer import plain

PINS = {"LED_R": "PA5", "LED_G": "PA6", "MCU_TX": "PA9", "MCU_RX": "PA10", "SCL": "PB6", "SDA": "PB7", "BTN": "PB0", "MOTOR": "PB1", "AUX": "PA1"}
STM32 = {       # library, order code, flash and RAM in KB from the order code (datasheets, table of the device summary)
    "f030": ("F0:STM32F030C8Tx", "STM32F030C8T6", 64, 8), "f042": ("F0:STM32F042C6Tx", "STM32F042C6T6", 32, 6),
    "f072": ("F0:STM32F072CBTx", "STM32F072CBT6", 128, 16), "f103": ("F1:STM32F103C8Tx", "STM32F103C8T6", 64, 20),
    "f401": ("F4:STM32F401CCUx", "STM32F401CCU6", 256, 64), "f405": ("F4:STM32F405RGTx", "STM32F405RGT6", 1024, 128),
    "f407": ("F4:STM32F407VGTx", "STM32F407VGT6", 1024, 128), "f411": ("F4:STM32F411CEUx", "STM32F411CEU6", 512, 128),
    "f412": ("F4:STM32F412RETx", "STM32F412RET6", 512, 256), "f429": ("F4:STM32F429ZITx", "STM32F429ZIT6", 2048, 192),
    "f439": ("F4:STM32F439ZITx", "STM32F439ZIT6", 2048, 192), "f746": ("F7:STM32F746ZGTx", "STM32F746ZGT6", 1024, 320),
    "f777": ("F7:STM32F777ZITx", "STM32F777ZIT6", 2048, 512), "h753": ("H7:STM32H753VITx", "STM32H753VIT6", 2048, 512),
    "l072": ("L0:STM32L072CBTx", "STM32L072CBT6", 128, 20)}
# (GPIOA, its AFRH holds PA9 and PA10; GPIOB, its AFRL holds PB6 and PB7; USART1_BRR) and (AF of USART1 there, AF of I2C1, clock)
GPIO_F0, GPIO_F4, GPIO_H7 = (0x48000024, 0x48000420, 0x4001380C), (0x40020024, 0x40020420, 0x40011008), (0x58020024, 0x58020420, 0x4001100C)
REGISTERS = {"f0": (GPIO_F0, 1, 1, 8e6), "f4": (GPIO_F4, 7, 4, 16e6), "f7": ((0x40020024, 0x40020420, 0x4001100C), 7, 4, 16e6), "h7": (GPIO_H7, 7, 4, 64e6),
             "l0": ((0x50000024, 0x50000420, 0x4001380C), 4, 1, 16e6)}


@pytest.fixture(scope="module", autouse=True)
def _tidy():
    yield
    B.clean()


def need(*programs):
    if gone := [p for p in programs if not shutil.which(p)]:
        raise unittest.SkipTest(f"not on this computer: {', '.join(gone)}")


def stm32(name: str) -> str:
    need("arm-none-eabi-gcc")
    lib, value, *_ = STM32[name]
    return B.once(name, lambda: B.board(f"MCU_ST_STM32{lib}", value, PINS))


def called(tool: str, **args):
    """The tool as a client calls it, its answer read as a client reads it."""
    return plain(json.loads("".join(b.text for b in asyncio.run(app.mcp.call_tool(tool, args)))))


def errors_of(out: dict) -> list:
    return [*out["build"]["errors"], *out["build"]["warnings"], *out.get("errors", []), *out["pins"]["findings"]]


def does_its_work(out: dict, uart: str, name: str, i2c: str | None, uart_typed: str = "hi"):
    """The first program's behaviour on the board, whichever chip."""
    assert out["build"]["ok"] and not errors_of(out) and out["pins"]["passed"], out
    said = out["uart"][uart]
    parts = f"{i2c}: 0x48\n" if i2c else ""
    assert said == f"{name} ready\n{parts}BTN pressed\nBTN released\n{uart_typed}", said
    for led in ("D1", "D2"):
        on = [(e["t"], e["on"]) for e in out["leds"] if e["led"] == led and e["t"] > 0.01]
        assert len(on) >= 2 and [x for _, x in on] == [i % 2 == 0 for i in range(len(on))], (led, on)      # dark until the first turn
        assert all(abs(b - a - 0.25) < 0.012 for (a, _), (b, _) in zip(on, on[1:])), (led, on)


INPUTS = [{"at": 0.9, "press": "SW1"}, {"at": 1.0, "release": "SW1"}]


@pytest.mark.parametrize("name", STM32)
def test_an_stm32_board_runs_its_first_firmware(name):
    """Catches: a wrong start-up file, clock, register layout or alternate function for one of the families, sizes held against another
    chip's, a pin set up the wrong way round."""
    sch, (_, value, flash, ram) = stm32(name), STM32[name]
    made = create_firmware(sch)
    assert made["console"] == {"uart": "USART1", "baud": 115200} and made["problems"] == []
    assert [u["pin"] for u in made["undecided"]] == ["PA1"], made["undecided"]
    family = name[:2]
    reads = [{"at": 0.5, "read": a} for a in REGISTERS[family][0]] if family in REGISTERS else []
    # Arm's own GCC warns of a segment that can be written and run; Ubuntu's only when asked to
    out = run_firmware(sch, made["dir"], seconds=1.2, inputs=[*reads, *INPUTS, {"at": 1.1, "uart": "usart1", "text": "hi"}], build={"args": ["-Wl,--warn-rwx-segments"]})
    does_its_work(out, "usart1", "board", "I2C1")
    b = out["build"]
    assert (b["flash"]["of"], b["ram"]["of"]) == (flash * 1024, ram * 1024) and 1000 < b["flash"]["used"] < 4000
    if reads:
        (_, _, _), uart_af, i2c_af, hz = REGISTERS[family]
        afrh, afrl, brr = (e["value"] for e in out["inputs"][:3])
        assert (afrh >> 4 & 0xFF, afrl >> 24) == (uart_af * 0x11, i2c_af * 0x11), (hex(afrh), hex(afrl))
        assert abs(hz / brr / 115200 - 1) < 0.01, brr
    assert value in (Path(made["dir"]) / "pins.json").read_text(encoding="utf-8")


def _avr_ready():
    need("avr-gcc")
    try:
        fwsim.node_exe()
        fwsim.find_package("avr8js")
    except FileNotFoundError as e:
        raise unittest.SkipTest(str(e)) from None


def test_an_atmega328p_board_runs_its_first_firmware():
    """With a 16 MHz crystal, a flash chip on SPI and its select on PB2, a pot. Catches: a program timed for another clock (the LEDs'
    250 ms), a baud rate that the clock can't make, the crystal's pins taken for free ones."""
    _avr_ready()
    sch = B.board("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU", {
        "LED_R": "PD7", "LED_G": "PD6", "MCU_TX": "PD1", "MCU_RX": "PD0", "SCL": "PC5", "SDA": "PC4", "BTN": "PD2", "MOTOR": "PB1", "AUX": "PB0"},
        {"Y1": ("Device:Crystal", "16MHz"), "U3": ("Memory_Flash:W25Q32JVSS", "W25Q32JVSS"), "RV1": ("Device:R_Potentiometer", "10k")},
        {"X1": "U1.PB6 Y1.1", "X2": "U1.PB7 Y1.2", "SCK": "U1.PB5 U3.6", "MOSI": "U1.PB3 U3.5", "MISO": "U1.PB4 U3.2", "FCS": "U1.PB2 U3.1",
         "+3V3": "U3.8 RV1.1", "GND": "U3.4 RV1.3", "POT": "U1.PC0 RV1.2"})
    made = create_firmware(sch)
    use = {p["pin"]: p["function"] for p in made["pins"]}
    assert use == {"PD7": "GPIO_Output", "PD6": "GPIO_Output", "PD1": "USART0_TX", "PD0": "USART0_RX", "PC5": "TWI0_SCL", "PC4": "TWI0_SDA", "PD2": "GPIO_Input",
                   "PB1": "GPIO_Output", "PB5": "SPI0_SCK", "PB3": "SPI0_MOSI", "PB4": "SPI0_MISO", "PB2": "GPIO_Output", "PC0": "GPIO_Analog"}, use
    assert set(made["left"]) == {"PB6", "PB7"} and [u["pin"] for u in made["undecided"]] == ["PB0"] and made["clock_hz"] == 16_000_000
    baud = made["console"]["baud"]
    assert abs(16e6 / 8 / round(16e6 / 8 / baud) / baud - 1) < 0.015
    assert "lfuse:w:0xFF" in (Path(made["dir"]) / "README.md").read_text(encoding="utf-8")
    out = run_firmware(sch, made["dir"], seconds=1.2, inputs=[*INPUTS, {"at": 1.1, "uart": "usart0", "text": "hi"}])
    # the simulator has no parts on I2C: the list is there and empty
    out["uart"]["usart0"] = out["uart"]["usart0"].replace("TWI0:\n", "")
    does_its_work(out, "usart0", "board", None)
    assert out["build"]["flash"]["of"] == 32768 and out["build"]["ram"]["of"] == 2048


def test_an_attiny85_board_blinks_at_its_own_clock():
    """A new ATtiny85 starts at 1 MHz; the program turns the divider off and counts for 8 MHz. Catches: LEDs eight times too slow."""
    _avr_ready()
    sch = B.board("MCU_Microchip_ATtiny:ATtiny85-20S", "ATtiny85-20S", {"LED_R": "PB0", "LED_G": "PB1", "BTN": "PB2"})
    made = create_firmware(sch)
    assert made["console"] is None and made["clock_hz"] == 8_000_000
    out = run_firmware(sch, made["dir"], seconds=1.2)
    assert out["build"]["ok"] and not errors_of(out) and out["build"]["flash"]["of"] == 8192
    on = [e["t"] for e in out["leds"] if e["led"] == "D1"]
    assert len(on) >= 3 and all(abs(b - a - 0.25) < 0.003 for a, b in zip(on, on[1:])), on


def test_an_rp2040_board_runs_its_first_firmware():
    """On the Pico SDK, with the flash size of the chip on the board. Catches: UART or I2C on pins that can't be it, a 2 MB limit held
    against a 16 MB flash."""
    need("arm-none-eabi-gcc", "cmake", "ninja")
    if not (Path(os.environ.get("PICO_SDK_PATH", "")) / "pico_sdk_init.cmake").is_file():
        raise unittest.SkipTest("PICO_SDK_PATH does not name the Pico SDK")
    fwsim.find_package("rp2040js")
    sch = B.board("MCU_RaspberryPi:RP2040", "RP2040", {"LED_R": "GPIO25", "LED_G": "GPIO24", "MCU_TX": "GPIO0", "MCU_RX": "GPIO1", "SCL": "GPIO21",
                                                      "SDA": "GPIO20", "BTN": "GPIO5", "MOTOR": "GPIO7", "AUX": "GPIO10"},
                  {"Y1": ("Device:Crystal", "12MHz"), "U3": ("Memory_Flash:W25Q128JVS", "W25Q128JVSIQ")}, {"XIN": "U1.20 Y1.1", "XOUT": "U1.21 Y1.2", "QCS": "U1.56 U3.1"})
    made = create_firmware(sch)
    assert {p["pin"]: p["function"] for p in made["pins"] if p["name"].startswith("BUS")} == {
        "GPIO0": "UART0_TX", "GPIO1": "UART0_RX", "GPIO20": "I2C0_SDA", "GPIO21": "I2C0_SCL"}
    out = run_firmware(sch, made["dir"], seconds=1.2, inputs=[*INPUTS, {"at": 1.1, "uart": "uart0", "text": "hi"}])
    out["uart"]["uart0"] = out["uart"]["uart0"].replace("I2C0:\n", "")
    out["build"]["warnings"] = [w for w in out["build"]["warnings"] if "TinyUSB submodule" not in w["text"]]       # of the SDK, as cloned
    does_its_work(out, "uart0", "board", None)
    assert out["build"]["flash"]["of"] == 16 << 20 and out["build"]["ram"]["of"] == 264 * 1024


# ----------------------------------------------------------------------------- through the server
def test_create_edit_compile_run_as_a_client_does():
    """Each step through the MCP interface: create, a compile error by file and line, the mended program compiled and run, the sizes and
    pins with it. Catches: a run after a failed compile, an error without its place, an old ELF run in place of the new one."""
    sch = stm32("f072")
    made = called("create", firmware={"schematic": sch, "out_dir": str(B.DIR / "client"), "pins": {"PA1": "GPIO_Output"}})
    assert made["undecided"] == [] and "PIN_AUX" in [p["name"] for p in made["pins"]]
    good = '#include "board.h"\nint main(void)\n{\n    board_init();\n    uart_write(CONSOLE, "one");\n    pin_write(PIN_AUX, true);\n    for (;;) {}\n}\n'
    out = called("run_firmware", schematic=sch, elf=made["dir"], build={"files": {"src/main.c": good}}, seconds=0.05)
    assert out["uart"] == {"usart1": "one"}, out
    bad = good.replace('"one");', 'two);').replace("true);", "true)")
    out = called("run_firmware", schematic=sch, elf=made["dir"], build={"files": {"src/main.c": bad}}, seconds=0.05)
    assert not out["build"]["ok"] and "uart" not in out and out["ran_seconds"] == 0, out
    places = {(e["file"], e["line"]): e["text"] for e in out["build"]["errors"]}
    assert set(places) == {("src/main.c", 5), ("src/main.c", 6)} and "'two' undeclared" in places["src/main.c", 5] and "expected ';'" in places["src/main.c", 6], places
    out = called("run_firmware", schematic=sch, elf=made["dir"], build={"files": {"src/main.c": good.replace("one", "three")}}, seconds=0.05)
    assert out["uart"] == {"usart1": "three"} and out["pins"]["passed"] and out["build"]["flash"]["percent"] < 5, out
    out = called("run_firmware", elf=made["dir"], build={"only": True})
    assert out["build"]["ok"] and set(out) == {"build"}


@pytest.mark.parametrize("name", ["f411", "f072", "h753"])
def test_a_part_on_spi_answers_the_edited_program(name):
    """The LIS3DH's WHO_AM_I register reads 0x33 (datasheet section 8.6) with spi_transfer, on the three kinds of STM32 SPI. Its pins are
    named for I2C as well (SDA/SDI/SDO). Catches: SPI set up on the wrong pins or left off, a select that is active high, its I2C names
    taken for the bus."""
    need("arm-none-eabi-gcc")
    lib, value, *_ = STM32[name]
    sck, miso, mosi, unit = ("PE2", "PE5", "PE6", "SPI4") if name == "h753" else ("PB3", "PB4", "PB5", "SPI1")     # Renode's H753 has SPI4 alone
    sch = B.board(f"MCU_ST_STM32{lib}", value, {**PINS, "LED_R": "PA7", "SCK": sck, "MISO": miso, "MOSI": mosi, "ACS": "PA15"},
                  {"U3": ("Sensor_Motion:LIS3DH", "LIS3DH")}, {"SCK": "U3.4", "MOSI": "U3.6", "MISO": "U3.7", "ACS": "U3.8", "+3V3": "U3.1 U3.14", "GND": "U3.5 U3.12"})
    made = create_firmware(sch)
    use = {p["pin"]: (p["function"], p["name"]) for p in made["pins"]}
    assert use[sck] == (f"{unit}_SCK", f"BUS_{unit}") and use[mosi][0] == f"{unit}_MOSI" and use[miso][0] == f"{unit}_MISO", use
    assert use["PA15"] == ("GPIO_Output", "PIN_ACS"), use
    program = '''#include "board.h"
int main(void)
{
    uint8_t out[2] = {0x80 | 0x0F}, in[2] = {0};
    board_init();
    pin_write(PIN_ACS, true);
    spi_transfer(0, out, in, 2);
    pin_write(PIN_ACS, false);
    uart_write(CONSOLE, in[1] == 0x33 ? "LIS3DH" : "wrong");
    for (;;) {}
}
'''
    out = run_firmware(sch, made["dir"], seconds=0.05, build={"files": {"src/main.c": program}})
    assert not errors_of(out) and out["uart"]["usart1"] == "LIS3DH", out
    if name == "h753":      # SPI1 to 3 run on PLL1 after reset, which nobody starts: SPI123SEL (RM0433, RCC_D2CCIP1R, offset 0x50, bits 14:12) = 4, the
        code = subprocess.run([shutil.which("arm-none-eabi-objdump"), "-d", "--disassemble=board_init", out["build"]["elf"]], capture_output=True, text=True, check=True).stdout
        assert re.search(r"bic\S*\s.*#28672.*\n(?:.*\n)?.*orr\S*\s.*#16384.*\n(?:.*\n)?.*str\S*\s.*#80\]", code), code      # oscillator; Renode keeps no such register


def test_a_register_read_over_i2c():
    """The LM75B's temperature hysteresis register after reset is 75 C, 0x4B00 (datasheet table 11), on both kinds of STM32 I2C.
    Catches: the repeated start or the last byte's refusal done wrong, which finding the address doesn't show."""
    program = '''#include "board.h"
int main(void)
{
    uint8_t reg = 2, got[2] = {0}, set[3] = {2, 0x12, 0x80};
    board_init();
    bool ok = i2c_transfer(BUS_I2C1, 0x48, &reg, 1, got, 2) && got[0] == 0x4B && got[1] == 0;
    uart_write(CONSOLE, ok ? "read " : "wrong ");
    ok = i2c_transfer(BUS_I2C1, 0x48, set, 3, NULL, 0) && i2c_transfer(BUS_I2C1, 0x48, &reg, 1, got, 2) && got[0] == 0x12 && got[1] == 0x80;
    uart_write(CONSOLE, ok ? "written " : "wrong ");
    ok = i2c_transfer(BUS_I2C1, 0x48, &reg, 1, got, 1) && got[0] == 0x12;
    uart_write(CONSOLE, ok ? "one " : "wrong ");
    uart_write(CONSOLE, i2c_transfer(BUS_I2C1, 0x50, &reg, 1, got, 2) ? "ghost" : "none");
    for (;;) {}
}
'''
    for name in ("f411", "f072", "f103", "h753"):
        sch = stm32(name)
        made = create_firmware(sch, str(B.DIR / f"i2c-{name}"))
        out = run_firmware(sch, made["dir"], seconds=0.3, build={"files": {"src/main.c": program}})
        assert not errors_of(out) and out["uart"]["usart1"] == "read written one none", (name, out["uart"], out["errors"])


# ----------------------------------------------------------------------------- the pins
def test_what_the_schematic_leaves_open_is_named_and_settled_by_the_caller():
    """Catches: a header pin given a direction, a settlement dropped or checked against nothing, a chip that can't be created for taken."""
    sch = stm32("f411")
    out = str(B.DIR / "open")
    made = create_firmware(sch, out)
    assert made["undecided"] == [{"pin": "PA1", "net": "AUX", "why": "J2.2 Pin_2: nothing says which way it goes"}]
    assert "PIN_AUX" not in (Path(out) / "src" / "board_pins.h").read_text(encoding="utf-8")
    made = create_firmware(sch, out, pins={"PA1": {"function": "GPIO_Input", "pull": "up", "on": 0}, "PB0": "none"})
    got = {p["pin"]: p for p in made["pins"]}
    assert got["PA1"]["pull"] == "up" and "PB0" not in got and made["left"]["PB0"] == "you said so" and made["undecided"] == []
    kept = {p["pin"]: p for p in create_firmware(sch, out)["pins"]}         # what was settled holds the next time
    assert kept["PA1"]["pull"] == "up" and "PB0" not in kept
    assert "PB0" in [p["pin"] for p in create_firmware(sch, out, pins={"PB0": None})["pins"]]
    for bad, why in (({"PA1": "USART1_TX"}, "has no USART1_TX there"), ({"PZ9": "GPIO_Output"}, "not a GPIO pin"), ({"PA1": {"function": "GPIO_Input", "level": 1}}, "unknown keys"),
                     ({"PA1": {"function": "GPIO_Input", "on": 2}}, "0 or 1")):
        with pytest.raises(ValueError, match=why):
            create_firmware(sch, out, pins=bad)
    g0 = B.board("MCU_ST_STM32G0:STM32G071K8TxN", "STM32G071K8T6N", {"LED_R": "PA5"})
    with pytest.raises(ValueError, match="no firmware project can be created for U1 .*CubeMX"):
        create_firmware(g0)


def test_bus_lines_that_do_not_fit_are_named():
    """SCL and SDA on pins without I2C, and one line on two pins of the same unit. Catches: a guess, or an input made of an I2C line."""
    sch = B.board("MCU_ST_STM32F4:STM32F411CEUx", "STM32F411CEU6", {"SCL": "PA1", "SDA": "PA2", "MCU_TX": "PA9"})
    made = create_firmware(sch)
    assert {u["pin"] for u in made["undecided"]} == {"PA1", "PA2"} and all("I2C" in u["why"] for u in made["undecided"]), made["undecided"]
    assert [p["function"] for p in made["pins"]] == ["USART1_TX"]


TRICKY = {"U3": ("Interface_UART:SP3485EN", "SP3485"), "U4": ("Interface_CAN_LIN:TJA1051T", "TJA1051T"), "Q2": ("Transistor_FET:AO3401A", "AO3401A"),
          "Q3": ("Transistor_FET:AO3401A", "AO3401A"), "U5": ("Regulator_Linear:AP2112K-3.3", "AP2112K-3.3"), "U6": ("Regulator_Linear:AP2112K-3.3", "AP2112K-3.3"),
          "U7": ("Amplifier_Operational:MCP6001-OT", "MCP6001"), "U8": ("Sensor_Motion:LIS3DH", "LIS3DH"), "R5": ("Device:R", "10k"), "R6": ("Device:R", "100k"),
          "J3": ("Connector_Generic:Conn_01x02", "ext"), "U9": ("Regulator_Linear:AP2112K-3.3", "AP2112K-3.3"), "Q4": ("Transistor_FET:IRF7324", "IRF7324"),
          "Q5": ("Transistor_FET:AO3401A", "AO3401A"), "R7": ("Device:R", "10k"), "U10": ("Regulator_Linear:AP2112K-3.3", "AP2112K-3.3")}


def test_a_board_with_traps_is_neither_driven_against_nor_switched_on_at_start():
    """An STM32F103 with an RS-485 driver, a CAN transceiver, P-channel MOSFETs and regulators with and without a resistor that holds them,
    I2C2 and SPI2 on their only pins, an LED on the crystal's pin. What each pin must be follows from the parts' datasheets. Catches: a TX
    set against another part's output, a load that is on after reset, `true` that switches it off, a gate held at 5 V driven with 3.3 V, one level for DE and ~{RE} guessed, two
    pins driving one net, a 5V_EN net taken for a rail."""
    need("arm-none-eabi-gcc")
    sch = B.board("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6, spare one", {
        "LED_R": "PD0", "LED_G": "PC13", "MCU_TX": "PA9", "MCU_RX": "PA10", "SCL": "PB10", "SDA": "PB11", "BTN": "PC14", "RS485_TX": "PA2", "RS485_RX": "PA3", "RS485_DIR": "PB1",
        "CAN_RX": "PB8", "CAN_TX": "PB9", "GATE_HELD": "PA4", "GATE_BARE": "PA5", "EN_HELD": "PA6", "5V_EN": "PA7", "SENSE": "PB0", "EXT_EN": "PA8",
        "SCK": "PB13", "MISO": "PB14", "MOSI": "PB15", "ACS": "PB12", "GATE_5V": "PB5", "GATE_DUAL": "PB6", "TWICE": "PA11"}, TRICKY,
        {"RS485_TX": "U3.4", "RS485_RX": "U3.1", "RS485_DIR": "U3.2 U3.3", "CAN_RX": "U4.4", "CAN_TX": "U4.1", "GATE_HELD": "Q2.1 R5.1", "GATE_BARE": "Q3.1", "EN_HELD": "U5.3 R6.1",
         "5V_EN": "U6.3", "SENSE": "U7.1", "EXT_EN": "J3.1 U9.3", "GATE_5V": "Q5.1 R7.1", "+5V": "R7.2", "GATE_DUAL": "Q4.2", "TWICE": "U1.PA12 U10.3", "SCK": "U8.4", "MOSI": "U8.6", "MISO": "U8.7", "ACS": "U8.8", "+3V3": "R5.2 R6.2 U3.8", "GND": "U3.5 U4.2 U7.2 J3.2 U8.5"})
    made = create_firmware(sch)
    use = {p["pin"]: p["function"] for p in made["pins"]}
    want = {"PD0": "GPIO_Output", "PC13": "GPIO_Output", "PC14": "GPIO_Input", "PA9": "USART1_TX", "PA10": "USART1_RX", "PB10": "I2C2_SCL", "PB11": "I2C2_SDA", "PA2": "USART2_TX",
            "PA3": "USART2_RX", "PA4": "GPIO_Output", "PA6": "GPIO_Output", "PA7": "GPIO_Output", "PB13": "SPI2_SCK", "PB14": "SPI2_MISO", "PB15": "SPI2_MOSI", "PB12": "GPIO_Output"}
    assert use == want, made
    why = {u["pin"]: u["why"] for u in made["undecided"]}
    assert set(why) == {"PB1", "PB8", "PB9", "PA5", "PB0", "PA8", "PB5", "PB6", "PA11", "PA12"}, why
    for pin, word in (("PB1", "opposite"), ("PB8", "CAN"), ("PB9", "CAN"), ("PA5", "switched on by a low"), ("PB0", "amplifier"), ("PA8", "connector"),
                      ("PB5", "up to +5V"), ("PB6", "switched on by a low"), ("PA11", "PA12"), ("PA12", "PA11")):
        assert word in why[pin], (pin, why[pin])
    out = run_firmware(sch, made["dir"], seconds=1.2, inputs=[{"at": 0.1, "read": 0x4001080C}, *INPUTS, {"at": 1.1, "uart": "usart1", "text": "hi"}])
    does_its_work(out, "usart1", "board", "I2C2")
    assert out["inputs"][0]["value"] & 0xD0 == 0x50, hex(out["inputs"][0]["value"])            # GPIOA_ODR: PA4 and PA6 high, PA7 low
    tables = (Path(made["dir"]) / "src" / "board_pins.h").read_text(encoding="utf-8")
    for row in ("{GPIOA, 4, OUTPUT, NO_PULL, 0, 1}", "{GPIOA, 6, OUTPUT, NO_PULL, 1, 1}", "{GPIOA, 7, OUTPUT, NO_PULL, 1, 0}"):       # its level when on, its level at the start
        assert row in tables, tables
    settled = create_firmware(sch, made["dir"], pins={"PA5": "GPIO_Output", "PB5": "GPIO_Output", "PA3": "GPIO_Output"})
    rows = (Path(made["dir"]) / "src" / "board_pins.h").read_text(encoding="utf-8")
    assert "{GPIOA, 5, OUTPUT, NO_PULL, 0, 1}" in rows and "{GPIOB, 5, OUTPUT, NO_PULL, 0, 1}" in rows, rows
    assert any("+5V" in p and p.startswith("PB5") for p in settled["problems"]) and any("U3.1 RO drives" in p for p in settled["problems"]), settled["problems"]
    assert "AFIO_MAPR_PD01_REMAP" in tables and "STM32F103C8T6 */" in (Path(made["dir"]) / "link.ld").read_text(encoding="utf-8").replace(". */", " */")


def test_a_lin_transceivers_lines_are_a_serial_port():
    """The TJA1029 names TXD and RXD from the microcontroller's side, and its RXD is an open drain (datasheet table 3). Catches: RXD made
    a plain input, the right wiring called crossed, and a crossed one passed."""
    lin = {"U3": ("Interface_CAN_LIN:TJA1029T", "TJA1029T")}
    for tx, rx, right in (("U3.4", "U3.1", True), ("U3.1", "U3.4", False)):
        sch = B.board("MCU_ST_STM32F4:STM32F411CEUx", "STM32F411CEU6", {"LIN_T": "PA2", "LIN_R": "PA3"}, lin, {"LIN_T": tx, "LIN_R": rx, "GND": "U3.5"})
        made = create_firmware(sch, pins=None if right else {"PA2": "USART2_TX", "PA3": "USART2_RX"})
        assert {p["pin"]: p["function"] for p in made["pins"]} == {"PA2": "USART2_TX", "PA3": "USART2_RX"}, made
        checked = check_firmware_pins(sch, str(Path(made["dir"]) / "pins.json"))
        assert checked["passed"] is right, checked


def test_an_led_on_a_line_that_another_chip_drives_is_not_the_programs():
    """A CAN transceiver's receive line with an LED on it that shows the traffic. Mistake caught: the LED taken for the
    microcontroller's own, so the first program drove the line against the transceiver (seen on examples/NodeX-F407)."""
    can = {"U3": ("Interface_CAN_LIN:SN65HVD230", "SN65HVD230"), "R9": ("Device:R", "330"), "D9": ("Device:LED", "red")}
    sch = B.board("MCU_ST_STM32F4:STM32F407VGTx", "STM32F407VGT6", {"CAN_RX": "PD0", "LED_R": "PA5"}, can,
                  {"CAN_RX": "U3.4 D9.1", "LED_CAN": "D9.2 R9.1", "+3V3": "R9.2 U3.3", "GND": "U3.2"})
    made = create_firmware(sch)
    driven = {p["pin"] for p in made["pins"] if p["function"] == "GPIO_Output"}
    assert driven == {"PA5"}, made
    assert check_firmware_pins(sch, str(Path(made["dir"]) / "pins.json"))["passed"], made


def test_a_watch_crystal_is_not_the_programs_clock():
    """32.768 kHz on an ATmega328P is Timer 2's (datasheet, Asynchronous Operation). Catches: a program timed for 32 kHz, and a fuse
    setting with which the chip stops answering."""
    _avr_ready()
    sch = B.board("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU", {"LED_R": "PD7", "LED_G": "PD6", "SCL": "PC5"},
                  {"Y1": ("Device:Crystal", "32.768kHz")}, {"X1": "U1.PB6 Y1.1", "X2": "U1.PB7 Y1.2"})
    made = create_firmware(sch)
    assert made["clock_hz"] == 8_000_000 and "lfuse" not in (Path(made["dir"]) / "README.md").read_text(encoding="utf-8")
    out = run_firmware(sch, made["dir"], seconds=0.8)
    on = [e["t"] for e in out["leds"] if e["led"] == "D1"]
    assert len(on) >= 3 and all(abs(b - a - 0.25) < 0.003 for a, b in zip(on, on[1:])), out


def test_an_atmegas_select_pin_that_another_part_drives_stays_an_input():
    """On an ATmega328P a low on PB2, while it is an input, ends the SPI master's work. Catches: PB2 driven against the sensor that
    interrupts on it; an SPI transfer that then waits for ever."""
    _avr_ready()
    pins = {"LED_R": "PD7", "MCU_TX": "PD1", "MCU_RX": "PD0", "SCK": "PB5", "MOSI": "PB3", "MISO": "PB4", "FCS": "PB1", "INT": "PB2"}
    sch = B.board("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU", pins,
                  {"U3": ("Memory_Flash:W25Q32JVSS", "W25Q32JVSS"), "U4": ("Sensor_Motion:LIS3DH", "LIS3DH"), "R9": ("Device:R", "10k")},
                  {"SCK": "U3.6", "MOSI": "U3.5", "MISO": "U3.2", "FCS": "U3.1", "INT": "U4.11 R9.1", "GND": "U3.4 U4.5 R9.2", "+3V3": "U3.8 U4.14"})
    made = create_firmware(sch)
    use = {p["pin"]: p["function"] for p in made["pins"]}
    assert use["PB2"] == "GPIO_Input" and use["PB5"] == "SPI0_SCK" and any("PB2 is on INT" in p for p in made["problems"]), made
    program = '''#include "board.h"
int main(void)
{
    uint8_t out[1] = {0x9F};
    board_init();
    uart_write(CONSOLE, DDRB & 1 << PB2 ? "driven" : "left");
    uart_write(CONSOLE, spi_transfer(0, out, NULL, 1) ? " sent" : " refused");
    for (;;) {}
}
'''
    out = run_firmware(sch, made["dir"], seconds=0.1, build={"files": {"src/main.c": program}})
    assert out["build"]["ok"] and out["uart"]["usart0"] in ("left refused", "left sent"), out       # the simulator doesn't model the low


def test_rates_are_the_callers_to_set():
    """ATmega328P at 8 MHz, its registers read back and compared with the datasheet's tables 19-9 (UBRR0 with U2X0) and 18-5 (SPR1, SPR0,
    SPI2X). Catches: a setting that is dropped the next time, a rate above the one asked for, one that the clock can't make taken."""
    _avr_ready()
    sch = B.board("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU", {"MCU_TX": "PD1", "MCU_RX": "PD0", "SCK": "PB5", "MOSI": "PB3", "MISO": "PB4", "FCS": "PB1"},
                  {"U3": ("Memory_Flash:W25Q32JVSS", "W25Q32JVSS")}, {"SCK": "U3.6", "MOSI": "U3.5", "MISO": "U3.2", "FCS": "U3.1", "GND": "U3.4", "+3V3": "U3.8"})
    program = '#include <stdio.h>\n#include "board.h"\nint main(void)\n{\n    char s[24];\n    board_init();\n' \
              '    sprintf(s, "%u %u %u", UBRR0, SPCR & 3, SPSR & 1);\n    uart_write(CONSOLE, s);\n    for (;;) {}\n}\n'
    for settings, want, baud in ((None, "25 1 1", 38400), ({"baud": 9600, "spi_hz": 4_000_000}, "103 0 1", 9600), ({"spi_hz": 100_000}, "103 3 0", 9600), ({"baud": None, "spi_hz": None}, "25 1 1", 38400)):
        made = create_firmware(sch, settings=settings)
        assert made["console"]["baud"] == baud, made["console"]
        out = run_firmware(sch, made["dir"], seconds=0.1, build={"files": {"src/main.c": program}})
        assert out["uart"]["usart0"] == want, (settings, out)
    for bad in ({"baud": 115200}, {"baud": 0}, {"speed": 9600}, {"spi_hz": "fast"}):
        with pytest.raises(ValueError, match="settings: "):
            create_firmware(sch, settings=bad)


def test_another_chip_is_another_entry(monkeypatch):
    """An ATmega168PA, by an entry each in fw_chips.AVR and the simulator's chips. Catches: a chip's name or numbers written into the code."""
    import copy
    _avr_ready()
    assert fw_chips.chip_of(["ATmega168PA-AU"]) is None
    spec = copy.deepcopy(fwsim.CHIPS["atmega328p"]) | {"chip": "atmega168pa", "part": "ATMEGA168PA"}
    monkeypatch.setitem(fwsim.CHIPS, "atmega168pa", spec)
    monkeypatch.setitem(fw_chips.AVR, "atmega168pa", fw_chips.AVR["atmega328p"] | {"flash": 16384, "ram": 1024, "programmer": "m168pa"})
    sch = B.board("MCU_Microchip_ATmega:ATmega168PA-A", "ATmega168PA-AU", {"LED_R": "PD7", "SCL": "PC5", "SDA": "PC4", "MCU_TX": "PD1"})
    made = create_firmware(sch)
    b = run_firmware(sch, made["dir"], build={"only": True})
    assert b["build"]["ok"] and b["build"]["flash"]["of"] == 16384 and b["pins"]["passed"] and "m168pa" in made["to_a_real_chip"], b


def test_what_each_stm32_pin_can_be_is_what_kicads_symbol_says():
    """Every serial, I2C and SPI signal of the 15 lines' packages, against the alternate functions of KiCad's own symbols. Catches: a table
    of the family where the chip differs from it (F103 without I2C2, F030F4 with a USART2)."""
    from kicad_mcp.sch import schematic as SC
    from kicad_mcp.sim.firmware import pin_name
    from kicad_mcp.sch.netlist import pin_alternates
    sch = B.create_project(str(B.DIR / "symbols"), "s")["schematic"]
    small = {"f030f4": ("F0:STM32F030F4Px", "STM32F030F4P6"), "f103ze": ("F1:STM32F103ZETx", "STM32F103ZET6"), "l072v": ("L0:STM32L072VBTx", "STM32L072VBT6")}
    for i, (name, (lib, value, *_)) in enumerate({**STM32, **small}.items()):
        lib = f"MCU_ST_STM32{lib}"
        SC.add_symbol(sch, lib, 40 + i % 5 * 80, 60 + i // 5 * 200, ref=f"U{i + 1}", value=value)
        pins = {p["number"]: pin_name(p["name"]) for p in B.get_symbol_info(lib)["pins"]}
        want = {(m[1], m[2], pins[n]) for n, names in pin_alternates(sch, lib).items() for a in names
                if pins.get(n) and (m := re.fullmatch(r"(US?ART\d|I2C\d|SPI\d)_(TX|RX|SCL|SDA|SCK|MISO|MOSI)", a))}
        got = {(unit, line, p) for p in set(filter(None, pins.values())) for unit, line, _ in fw_chips.chip_of([value]).functions(p) if not unit.startswith("LP")}
        no_number = {("I2C2", "SCL", "PF6"), ("I2C2", "SDA", "PF7")} if name == "f030" else set()      # ST's own files give them no function number
        assert len(want) > 5 and got == want - no_number, (name, sorted(got ^ want))


def test_running_it_again_keeps_the_program_and_refuses_to_lose_an_edit():
    """Catches: main.c written over, an edited board.c lost without a word, a renewed schematic not reaching the pins."""
    sch = B.board("MCU_ST_STM32F0:STM32F072CBTx", "STM32F072CBT6", PINS)
    made = create_firmware(sch)
    d = Path(made["dir"])
    (d / "src" / "main.c").write_text("/* mine */\n", encoding="utf-8")
    B.draw(sch, {"D9": ("Device:LED", "blue")}, {"NEW": "D9.2", "GND": "D9.1"}, 3)
    from kicad_mcp.sch import schematic as SC
    number = next(p["number"] for p in B.get_symbol_info("MCU_ST_STM32F0:STM32F072CBTx")["pins"] if p["name"] == "PA8")
    SC.label_pin(sch, f"U1.{number}", "NEW")
    again = create_firmware(sch)
    assert "PIN_NEW" in [p["name"] for p in again["pins"]] and (d / "src" / "main.c").read_text(encoding="utf-8") == "/* mine */\n" and "kept" in again["program"]
    board_c = d / "src" / "board.c"
    board_c.write_text(board_c.read_text(encoding="utf-8") + "/* my change */\n", encoding="utf-8")
    before = {p: p.read_bytes() for p in d.rglob("*") if p.is_file()}
    with pytest.raises(FileExistsError, match=r"src/board\.c in .* is not as boardman wrote it"):
        create_firmware(sch)
    assert before == {p: p.read_bytes() for p in d.rglob("*") if p.is_file()}
    create_firmware(sch, overwrite=True)
    assert "my change" not in board_c.read_text(encoding="utf-8")
    (d / "README.md").write_text("mine\n", encoding="utf-8")
    (d / "src" / "main.c").rename(d / "src" / "app.c")
    again = create_firmware(sch)
    assert (d / "README.md").read_text(encoding="utf-8") == "mine\n" and not (d / "src" / "main.c").exists() and "src/app.c (yours" in again["program"]


def test_another_chip_leaves_nothing_of_the_first():
    """From an STM32F072 to an F103 in the same folder, and a folder with a Makefile. Catches: two start-up files in one program; a file
    of the user's removed, or their own project written into."""
    need("arm-none-eabi-gcc")
    first, out = stm32("f072"), B.DIR / "swap"
    create_firmware(first, str(out))
    (out / "vendor" / "mine.c").write_text("int mine;\n", encoding="utf-8")
    second = stm32("f103")
    made = create_firmware(second, str(out))
    assert not list(out.glob("vendor/*f0*")) and (out / "vendor" / "mine.c").exists() and list(out.glob("vendor/startup_*.s")) == [out / "vendor" / "startup_stm32f103xb.s"]
    assert run_firmware(elf=made["dir"], build={"only": True})["build"]["ok"]
    theirs = B.DIR / "theirs"
    theirs.mkdir()
    (theirs / "Makefile").write_text("all:\n", encoding="utf-8")
    with pytest.raises(FileExistsError, match="a project of your own .Makefile."):
        create_firmware(first, str(theirs))
    assert [p.name for p in theirs.iterdir()] == ["Makefile"]


# ----------------------------------------------------------------------------- the chips
def test_the_chip_and_its_sizes_come_from_the_part_number():
    """Catches: a flash code read from the package's letter, a KiCad symbol that stands for two sizes taken for the larger."""
    for name, flash, ram, header in (("STM32F103C8T6", 64, 20, "stm32f103xb"), ("STM32F103ZET6", 512, 64, "stm32f103xe"), ("STM32F072C_8-B_Tx", 64, 16, "stm32f072xb"),
                                     ("STM32F412CGU6", 1024, 256, "stm32f412cx"), ("STM32F030F4P6", 16, 4, "stm32f030x6"), ("STM32H753ZIT6", 2048, 512, "stm32h753xx")):
        chip = fw_chips.chip_of(["MCU", name])
        assert (chip.flash, chip.ram, chip.facts["header"]) == (flash * 1024, ram * 1024, header), name
    assert fw_chips.chip_of(["STM32G071CBT6", "ESP32-S3", ""]) is None and fw_chips.chip_of(["STM32F103CZT6"]) is None
    assert fw_chips.chip_of(["STM32F072C_8-B_Tx"]).note and fw_chips.limits_of("ATtiny85-20PU") == {"flash": 8192, "ram": 512}


def test_a_changed_download_is_not_used(work, monkeypatch):
    """Catches: ST's file taken without its hash, and one kept from before trusted though it was changed since."""
    import io
    monkeypatch.setenv("BOARDMAN_TOOLS", str(work))
    monkeypatch.setattr(fw_chips.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(b"something else"))
    chip = fw_chips.chip_of(["STM32F072CBT6"])
    with pytest.raises(ValueError, match="not used"):
        fw_chips.vendor_files(chip)
    assert not [p for p in Path(work).rglob("*") if p.is_file()]

    def offline(url, timeout):
        raise OSError("no route to host")
    monkeypatch.setattr(fw_chips.urllib.request, "urlopen", offline)
    fw_chips._archive.cache_clear()
    with pytest.raises(ConnectionError, match=r"python -m kicad_mcp\.fw_chips"):
        fw_chips.vendor_files(chip)


def test_st_files_come_from_the_archive_when_single_ones_are_refused(work, monkeypatch):
    """GitHub answered 503 for each single file for half an hour (27 Dec 2026), and gave whole archives. Catches: a new project that
    fails for that, an archive downloaded again for every file."""
    monkeypatch.setenv("BOARDMAN_TOOLS", str(work))
    real, asked = fw_chips.urllib.request.urlopen, []

    def busy(url, timeout):
        asked.append(url)
        if url.startswith("https://raw."):
            raise OSError("HTTP Error 503: Backend.max_conn reached")
        return real(url, timeout=timeout)
    monkeypatch.setattr(fw_chips.urllib.request, "urlopen", busy)
    files = fw_chips.vendor_files(fw_chips.chip_of(["STM32F072CBT6"]))
    assert {"startup_stm32f072xb.s", "stm32f072xb.h", "core_cm0.h", "LICENSE-cmsis_core.md"} <= set(files)
    assert sum("codeload" in url for url in asked) == 2, asked


def test_rp2040_pin_functions_are_the_sdks(work):
    """Against the Pico SDK's own table of pin functions (hardware/regs or io_bank0.h's enum). Catches: an instance off by one bank."""
    head = Path(os.environ.get("PICO_SDK_PATH", "")) / "src/rp2040/hardware_regs/include/hardware/regs/io_bank0.h"
    if not head.is_file():
        raise unittest.SkipTest("PICO_SDK_PATH does not name the Pico SDK")
    text = head.read_text(encoding="utf-8")
    names = {"rx": "RX", "tx": "TX", "sda": "SDA", "scl": "SCL", "sclk": "SCK"}
    for n in range(30):
        want = set()
        for unit, line in re.findall(rf"IO_BANK0_GPIO{n}_CTRL_FUNCSEL_VALUE_((?:UART|I2C|SPI)\d)_(\w+) ", text):
            line = line.lower().removesuffix("_n")
            if line in ("cts", "rts", "ss"):
                continue
            want.add((unit, {"rx": "MISO", "tx": "MOSI", "sclk": "SCK"}[line] if unit.startswith("SPI") else names[line]))
        got = {(u, ln) for u, ln, _ in fw_chips.chip_of(["RP2040"]).functions(f"GPIO{n}")}
        assert want == got, (n, want, got)
