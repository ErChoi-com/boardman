"""Firmware against the board: do the pins the firmware sets up match the schematic, and a Renode
simulation of this board built from the schematic.

Firmware pin choices come in many formats; each reader turns one into the same pin map, so the
checks and the export work for any chip:
  {"mcu": "STM32F401CCUx" | None, "pins": {"PA5": {"function": "GPIO_Output", "label": "LED_A",
   "pull": "up"|"down"|None, "dir": "out"|"in"|"analog"|"periph", "role": ("I2C1", "SCL")|None}}}
Readers: STM32CubeMX .ioc; Zephyr devicetree (.overlay / .dts: gpios = <&gpioa 5 ...>, STM32
pinctrl &i2c1_scl_pb6, nRF NRF_PSEL(UART_TX, 0, 6)); pins.json in the form above (function, label,
pull per pin; optional "sysclk_hz", the core clock, at which SysTick runs, and for an STM32's timers "apb1_prescaler" and
"apb2_prescaler" or the timers' own "apb1_timer_hz" and "apb2_timer_hz"): the way in for any other chip or toolchain.

Pin names are normalised across vendors (pin_name): PA5 / PA05 / PC13-ANTI_TAMP -> PA5,
AIN5/P0.29 / P0_29 -> P0.29, GPIO8 / GP8 / IO8 -> GPIO8; power and special pins -> None.

check_firmware_pins fails on (each finding names the pin):
- 'mcu': the firmware is for another part (CubeMX's lower-case 'x' is any letter);
- 'pin': a pin the chip on the board does not have;
- 'unwired': a pin the firmware uses that goes nowhere on the board;
- 'label': the firmware's name for a pin is a net the board wires to another pin (swapped pins);
- 'role': a bus line meets the wrong line of the part at the far end (SCL on SDA, TX on TXD);
- 'contention': a firmware output on a net another part drives;
- 'function': a function that the chip hasn't got on that pin, or a bus line on two pins (fw_pin_rules.py, as the next three);
- 'direction': an output on a button, on the programmer's line or on a flash chip's answer, an input on an LED;
- 'pull': against the button's own side, or down on an I2C line;
- 'clock': a core or an APB faster than the chip takes;
and warns on 'floating' (an input nothing drives or pulls, firmware pull included), 'unused' (a
wired GPIO the firmware never sets up) and 'label' (a name differing from the net's).

export_renode writes board.repl (the chip's Renode CPU file plus the board's LEDs and buttons on
their pins, polarity from the schematic, and the bus parts renode_parts finds a Renode model for)
and board.resc (load the board and the firmware ELF, open a terminal on each UART the firmware
uses). A bus part with no Renode class but a register table gets a model generated from the table
(renode_stub: <Part>Stub.cs in out_dir, which board.resc includes before loading the board). Parts on
the buses with no (usable) Renode model are listed in not_modelled with why.
export_renode also says, from the board alone, which UARTs reach a connector (uart_connectors).
run_firmware runs an ELF on that board in Renode headless for a span of virtual time, with timed
inputs if given (button presses, text typed into a UART, a sensor's reading), and returns
each UART's output, the changes of the LEDs and output pins (virtual time) and Renode's errors.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from . import fw_pin_rules, chip_platforms, peers, stm32_clocks, stm32_setup, usb_overlay
from ..answer import first
from ..app import mcp
from ..installed import how_to_get
from .elf_info import read_elf
from .fw_build import Options as BuildOptions
from .fw_chips import chip_of, limits_of, rcc_address
from .fwsim import chip_for
from .peers import Peer
from .cortex_fault import FAULT_REGISTERS, NO_FAULT_REGISTERS, fault
from ..checks.verdict import verdict
from ..silicon.description import pin_key

MIN_GPIO_PINS = 4                     # a part with fewer GPIO-named pins is not taken as the MCU
FW_SUFFIXES = (".ioc", ".json", ".overlay", ".dts")
PULLS = ("up", "down")
NO_PULL = ("none", "nopull", "no_pull")   # the same as no pull key (CubeMX GPIO_NOPULL)
IOC_PULL = {"GPIO_PULLUP": "up", "GPIO_PULLDOWN": "down"}
DTS_PULL = {"GPIO_PULL_UP": "up", "GPIO_PULL_DOWN": "down"}
# STM32 pinctrl label <instance>_<signal...>_p<port><pin>: i2c1_scl_pb6, tim2_ch1_pa0, usb_otg_fs_dm_pa11
DTS_PINCTRL_LABEL = r"(?P<inst>[a-z][a-z0-9]*)_(?P<line>[a-z0-9_]+?)_p(?P<port>[a-k])(?P<num>\d+)"
# a node named for a peripheral instance (first name token ends in its number): i2c0_default, uart1
DTS_INSTANCE = r"([a-z][a-z0-9]*\d)(?:_|$)"
BUS_CLASS = {"I2C": "I2C", "TWI": "I2C", "TWIM": "I2C", "TWIS": "I2C", "USART": "UART", "UART": "UART",
             "LPUART": "UART", "UARTE": "UART", "SPI": "SPI", "SPIM": "SPI"}
LINE_ALIAS = {"TX": "TX", "TXD": "TX", "RX": "RX", "RXD": "RX", "SCL": "SCL", "SDA": "SDA", "MOSI": "MOSI",
              "MISO": "MISO", "SCK": "SCK", "NSS": "CS", "CS": "CS", "CSN": "CS"}
# a far-end pin name -> its line, and the far lines a firmware line must not meet
FAR_LINE = {"SCL": "SCL", "SDA": "SDA", "TX": "TX", "TXD": "TX", "TXO": "TX", "RX": "RX", "RXD": "RX", "RXI": "RX",
            **dict.fromkeys(("MOSI", "COPI", "SDI", "DIN", "DI", "SI", "IO0"), "MOSI"),
            **dict.fromkeys(("MISO", "CIPO", "SDO", "DOUT", "DO", "SO", "IO1"), "MISO"),
            **dict.fromkeys(("SCK", "SCLK", "SPC", "CLK"), "SCK")}
CONTRA = {("I2C", "SCL"): {"SDA"}, ("I2C", "SDA"): {"SCL"}, ("UART", "TX"): {"TX"}, ("UART", "RX"): {"RX"},
          ("SPI", "MOSI"): {"MISO", "SCK"}, ("SPI", "MISO"): {"MOSI", "SCK"}, ("SPI", "SCK"): {"MOSI", "MISO"}}
DRIVER_TYPES = ("output", "open_collector", "open_emitter", "power_out", "tri_state")
RELEASED_TYPES = ("open_collector", "open_emitter")     # of those: at rest they let go, and the net is where its resistor holds it
CONNECTOR_PREFIXES = ("J", "P", "CN", "CON")
SWITCH_PREFIXES = ("SW", "S", "BTN", "KEY")
# Renode CPU files, most specific first (platforms/cpus/<file>.repl in Renode 1.17)
RENODE_CPUS = [
    (r"^STM32F4(?:2[79]|3[79])", "stm32f429"), (r"^STM32F412", "stm32f412"), (r"^STM32F4", "stm32f4"),
    (r"^STM32F042", "stm32f042"), (r"^STM32F072", "stm32f072"), (r"^STM32F0", "stm32f0"),
    (r"^STM32F10[0-3]", "stm32f103"), (r"^STM32F7[45]", "stm32f746"), (r"^STM32F7[67]", "stm32f777"),
    (r"^STM32H753", "stm32h753"), (r"^STM32L072", "stm32l072"),
    *((c["parts"], cpu) for cpu, c in chip_platforms.index().items()),           # boardman's own files: data/renode/chips
]
RENODE_FAMILIES = ("STM32F0 (F030/F042/F072), STM32F103, STM32F4 (F401/F405/F407/F411/F412/F429/F439), STM32F746, "
                   "STM32F777, STM32H753, STM32L072, " + ", ".join(c["chip"] for c in chip_platforms.index().values()))
# running firmware (run_firmware)
RENODE_ENV = "RENODE"                 # renode executable, or the folder holding it
RENODE_EXES = ("renode.exe", "renode")
SCRIPT_BYTES = 64 * 1024                # of a script that starts Renode: all of it
RENODE_ARGS = ("--disable-gui", "--plain", "--console")
RUN_SECONDS = 2.0                     # default virtual time to emulate
MAX_RUN_SECONDS = 600.0
RENODE_START_S = 60.0                 # wall-clock allowance for Renode to start and load the board
WALL_PER_VIRTUAL = 30.0               # wall seconds allowed per virtual second (a fast core runs below real time)
RENODE_LOG_LEVEL = 3                  # Renode's Error: warnings stay out of the log, but for sysbus (NOTHING_THERE)
RENODE_ERROR = re.compile(r"\[ERROR\]|There was an error|CPU abort|No such command")
MAX_ERRORS = 20
MAX_CHANGES = 1000                    # of the output pins, in the answer; outputs.txt has all
# an access to an address with nothing behind it. Renode logs it as a warning, on sysbus, in three forms: a bare address; one that
# its chip file names but doesn't model, (tag: '<name>'); and on a chip with an SVD file a register by its name, which reads as
# after a reset. The last two are real peripherals: no fault of the firmware, which runs as if they were dead
NOTHING_THERE = re.compile(r"(?:\[cpu\d*: (?P<pc>0x[0-9A-Fa-f]+)[^\]]*\] )?(?:\(tag: '(?P<tag>[^']+)'\) )?(?P<how>Read|Write)\w+ "
                           r"(?:of value 0x[0-9A-Fa-f]+ )?(?:from|to) (?:non existing peripheral at (?P<at>0x[0-9A-Fa-f]+)|"
                           r"an unimplemented register (?P<name>[^:]+):(?P<reg>\S+) \((?P<svd>0x[0-9A-Fa-f]+)\))")
NOTHING_BLOCK = 0x400                 # accesses this close are one peripheral: ST lays them out on 1 KB steps
# where each family has something, in 1 KB steps (address / 0x400, hex): the peripheral blocks of the makers' SVD files
# (cmsis-svd-data, STMicro; one family's files together, so what only another line of it has is not told
# apart), and what those leave out: USB and backup RAM, H7 RAMECC, F4 CCM RAM, L0 data EEPROM, F7 and H7 memory at its
# second address, the external memory areas and F1 bit-banding (ST's HAL starts the PLL through it; Renode has it on
# F4 only). Nordic's chips have theirs in chip_platforms
REAL_BLOCKS = [
    (r"^STM32F0", (
        "100000-100001 100004-100005 100008 10000A-10000C 10000E 100011-100019 10001B-10001E "
        "100040-100041 100045-100047 100049 10004B-10004C 10004E 100050-100052 100056 100080-100081 100084 100088 "
        "10008C 100090 120000-120005")),
    (r"^STM32F10[0-3]", (
        "88000-8FFFF 100000-100008 10000A-10000C 10000E-10000F 100011-100019 10001B-10001E 100040-100055 100060 "
        "100080-100081 100084 100088 10008C 108000-10FFFF 180000-280003")),
    (r"^STM32F4", (
        "40000-4003F 100000-10001F 100040-100041 100044-100049 10004B-100052 100054-10005C 100080-10008A 10008C "
        "10008E-100093 100098-100099 1000A0-1000A2 1000A4 1000AC-1000AE 100100-100200 140000-140004 140140 "
        "140180-140182 180000-280000 280004 300000-37FFFF")),
    (r"^STM32F7", (
        "0-F 800-FFF 100000-10001F 100040-100041 100044-100045 100047-100049 10004B-100052 100054-100057 10005A-10005E "
        "100080-10008A 10008C 10008E-100093 100098-100099 1000A0-1000A2 1000A4 1000AC-1000AE 100100-1001FF "
        "140000-140004 140140 140144-140147 140180-140182 180000-280007 300000-37FFFF")),
    (r"^STM32H7", (
        "0-3F 40000-4011F E2000-E2003 100000-100009 10000E-100017 10001B 10001D-10001F 100021-100022 100024-100025 100028-10002A "
        "100040-100041 100044-100045 10004C-10004D 100050-100052 100054 100056-100058 10005C-10005D 100080-100082 "
        "100088 1000A0-1000A4 100100-1002FF 120080 120084-120086 120089-12008D 140004-140007 14000C 144000-1443FF "
        "148000-148004 148008-14800C 148010 148014 148018-14801C 148020-148024 160000-160001 160003 160005 160007 "
        "160009-16000C 16000E-160010 160012 160015 160080-16008A 160091-160093 160095-160096 160098-160099 16009C 170004 "
        "180000-27FFFF 300000-37FFFF")),
    (r"^STM32L0", (
        "20200-20217 100000-100001 100004-100005 100009-10000C 10000E 100011-100019 10001B-10001F 100040-100042 "
        "100045 100047 100049 10004C 10004E 100056 100080 100084 100088 10008C 100090 100094 100098 140000-140004 "
        "140007")),
]
ALWAYS_REAL = ((0x1FF00000, 0x20000000), (0xE0000000, 0xE0100000))   # ST boot ROM, unique ID, option bytes; the core's own
DEBUG_UNIT = (0x5C001000, 0xE00E1000, 0xE0042000)     # DBGMCU: what a debugger may stop; start-up code sets it, and nothing follows
# ADC inputs run_firmware's inputs can drive, per Renode CPU file: (ADC peripheral, its reference volts,
# pin -> ADC channel). STM32F0: DS9826 (STM32F072x8/xB) Table 13 "pin definitions", additional
# functions: PA0-PA7 = ADC_IN0-7, PB0-PB1 = ADC_IN8-9, PC0-PC5 = ADC_IN10-15 (the same on F030 / F042);
# platforms/cpus/stm32f0.repl: adc: Analog.STM32F0_ADC, referenceVoltage 3.3, set by
# SetVoltage <microvolts> <channel>. The other CPU files' ADC models (STM32_ADC, STM32H7_ADC) take raw
# samples, not volts, or the file has none.
_F0_ADC = {**{f"PA{i}": i for i in range(8)}, "PB0": 8, "PB1": 9, **{f"PC{i}": 10 + i for i in range(6)}}
RENODE_ADC = {cpu: ("adc", 3.3, _F0_ADC) for cpu in ("stm32f0", "stm32f042", "stm32f072")}
# SysTick clock where the Renode CPU file's value is not the chip's: platforms/cpus/stm32f0.repl gives the NVIC
# 72 MHz (an F1 value), but an STM32F0 core runs at 48 MHz at most (DS9826 STM32F072x8/xB section 3.5), so 1 ms
# of firmware time passed in 0.67 ms. A firmware's own clock (pins.json "sysclk_hz", .ioc RCC.SYSCLKFreq_VALUE) wins.
RENODE_SYSTICK = {cpu: 48_000_000 for cpu in ("stm32f0", "stm32f042", "stm32f072")}
# chips whose clock registers Renode follows (STM32H7_RCC: SysTick and the timers, STM32L0_RCC: SysTick), from a crystal that it takes to be
# of `hse` Hz unless told; pins: where one is fitted
CLOCK_TREE = {"stm32h7": {"hse": 8_000_000, "pins": ("PH0", "PH1")}, "stm32l0": {"hse": 16_000_000, "pins": ("PH0", "PH1")}}
EVENT_ACTIONS = ("press", "release", "adc", "pin", "read", "uart", "part", "usb", "cable", "peer", "air")   # run_firmware inputs
EVENT_EXTRA = {"adc": ("volts",), "pin": ("level",), "uart": ("text", "hex"), "part": ("set",)}   # their other keys
# a switch inside another part (a thumbstick's push, an encoder's push): its pins' names
SWITCH_PIN = re.compile(r"SW(?:[_\d]|$)")
SWITCH_PIN_IN_SWITCH_PART = re.compile(r"S\d+$")


# ----------------------------------------------------------------------------- names
def pin_name(raw) -> str | None:
    """A vendor's pin name in one form (PA5, P0.29, GPIO8, GPIO26_ADC0 as GPIO26), or None for a power / special pin."""
    if not isinstance(raw, str):
        return None
    for tok in re.split(r"[/\s(),\-]+", raw.replace("~{", "").replace("}", "")):
        t = tok.upper()
        m = re.fullmatch(r"P([A-K])0*(\d{1,2})", t)
        if m:
            return f"P{m.group(1)}{int(m.group(2))}"
        m = re.fullmatch(r"P(\d)[._](\d{1,2})", t)
        if m:
            return f"P{m.group(1)}.{int(m.group(2))}"
        m = re.fullmatch(r"(?:GPIO|GP|IO)0*(\d{1,3})(?:_ADC\d)?", t)
        if m:
            return f"GPIO{int(m.group(1))}"
    return None


def _role(function: str):
    m = re.fullmatch(r"(I2C|TWIM|TWIS|TWI|LPUART|USART|UARTE|UART|SPIM|SPI)(\d*)_(\w+)", function.upper())
    if not m or m.group(3) not in LINE_ALIAS:
        return None
    return (m.group(1) + m.group(2), LINE_ALIAS[m.group(3)])


def _bus_class(inst: str) -> str:
    return BUS_CLASS[re.sub(r"\d+$", "", inst)]


def _dir(function: str, role) -> str:
    f = function.upper()
    if role or not f.startswith("GPIO"):
        return "periph"
    if "OUTPUT" in f:
        return "out"
    if "ANALOG" in f:
        return "analog"
    return "in"


def _entry(pin, function, label=None, pull=None, where="pins"):
    if not isinstance(function, str) or not function.strip():
        raise ValueError(f"{where}: pin {pin} needs a function (GPIO_Output, GPIO_Input, I2C1_SCL, ...)")
    if label is not None and not isinstance(label, str):
        raise TypeError(f"{where}: pin {pin} label must be text")
    if isinstance(pull, str) and pull.lower() in NO_PULL:
        pull = None
    if pull is not None and pull not in PULLS:
        raise ValueError(f"{where}: pin {pin} pull must be one of {PULLS}, none or absent")
    role = _role(function.strip())
    return {"function": function.strip(), "label": label or None, "pull": pull, "role": role,
            "dir": _dir(function.strip(), role)}


# ----------------------------------------------------------------------------- readers
def _ioc_function(signal: str, kv: dict) -> str:
    """A pin's function by its own name. CubeMX gives a signal that several modes can share a name of its own, and what it
    is in an SH. line: S_TIM3_CH1 with SH.S_TIM3_CH1.0=TIM3_CH1,PWM Generation1 CH1; GPXTI13 is GPIO_EXTI13."""
    shared = kv.get(f"SH.{signal}.0", "").split(",")[0].strip()
    return shared or re.sub(r"^GPXTI", "GPIO_EXTI", re.sub(r"^S_(?=TIM)", "", signal))


def _read_ioc(text: str) -> dict:
    kv = {}
    for line in text.splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    pins = {}
    for k, v in kv.items():
        if not k.endswith(".Signal"):
            continue
        key = k[:-len(".Signal")]
        pin = pin_name(key)
        if pin is None:
            continue                  # virtual pins (VP_SYS_VS_Systick) and shared signals
        pins[pin] = _entry(pin, _ioc_function(v, kv), kv.get(f"{key}.GPIO_Label"), IOC_PULL.get(kv.get(f"{key}.GPIO_PuPd", "")), "ioc")
    # the core's clock is behind the AHB's divider, but on an H7, and CubeMX works out the timers' itself
    clocks = {"sysclk_hz": ("HCLKFreq_Value", "SYSCLKFreq_VALUE"), "apb1_timer_hz": ("APB1TimFreq_Value", "Tim1OutputFreq_Value"),
              "apb2_timer_hz": ("APB2TimFreq_Value", "Tim2OutputFreq_Value")}
    if (kv.get("Mcu.Family") or "").upper() == "STM32H7":
        clocks["sysclk_hz"] = ("SYSCLKFreq_VALUE",)
    hz = {k: next((int(float(v)) for n in names if re.fullmatch(r"\d+(\.\d*)?", v := kv.get(f"RCC.{n}", ""))), 0) for k, names in clocks.items()}
    div = {f"apb{n}_prescaler": int(m[1]) for n in (1, 2) if (m := re.search(r"_DIV(\d+)$", kv.get(f"RCC.APB{n}CLKDivider", "")))}
    return {"mcu": kv.get("Mcu.UserName") or kv.get("Mcu.Name"), "pins": pins, **{k: v for k, v in hz.items() if v}, **div}


def _dts_pin(ctrl: str, num: int) -> str | None:
    m = re.fullmatch(r"gpio([a-k])", ctrl.lower())
    if m:
        return f"P{m.group(1).upper()}{num}"
    m = re.fullmatch(r"gpio(\d)", ctrl.lower())
    if m:
        return f"P{m.group(1)}.{num}"
    return None


def _dts_instance(node_name: str, kind: str) -> str | None:
    """The peripheral instance a pinctrl node is named after, if it is the psel's peripheral
    (i2c0_default for TWIM -> i2c0; group1 -> None), else None."""
    m = re.match(DTS_INSTANCE, node_name.split(":")[-1].strip().lower())
    if not m:
        return None
    base, kind = re.sub(r"\d+$", "", m.group(1)).upper(), kind.upper()
    same_bus = BUS_CLASS.get(base) is not None and BUS_CLASS.get(base) == BUS_CLASS.get(kind)
    return m.group(1) if same_bus or kind.startswith(base) else None


def _read_dts(text: str) -> dict:
    pins = {}
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
    # nodes: walk braces, keeping each node's name and its compatible
    stack = []
    for tok in re.finditer(r"([^{};]*)\{|\}|([^{};]*);", text):
        if tok.group(0) == "}":
            if stack:
                stack.pop()
            continue
        if tok.group(1) is not None:
            stack.append({"name": tok.group(1).strip(), "compatible": ""})
            continue
        stmt = tok.group(2).strip()
        if not stack:
            continue
        node = stack[-1]
        m = re.match(r'compatible\s*=\s*"([^"]+)"', stmt)
        if m:
            node["compatible"] = m.group(1)
            continue
        m = re.match(r'label\s*=\s*"([^"]+)"', stmt)
        if m:
            node["label"] = m.group(1)
            for pin in node.get("pins", []):
                pins[pin]["label"] = m.group(1)
            continue
        m = re.match(r"gpios\s*=\s*<&(\w+)\s+(\d+)\s+([\w|() ]+)>", stmt)
        if m:
            pin = _dts_pin(m.group(1), int(m.group(2)))
            if pin is None:
                continue
            parent = stack[-2] if len(stack) > 1 else {"name": "", "compatible": ""}
            keys = "keys" in parent["compatible"] or "button" in parent["name"].lower() or "key" in parent["name"].lower()
            pull = next((p for f, p in DTS_PULL.items() if f in m.group(3)), None)
            label = node.get("label") or node["name"].split(":")[-1].strip()
            pins[pin] = _entry(pin, "GPIO_Input" if keys else "GPIO_Output", label, pull, "dts")
            node.setdefault("pins", []).append(pin)
            continue
        m = re.match(r"pinctrl-\d+\s*=\s*<([^>]*)>", stmt)
        if m:
            for ref in re.findall(r"&(\w+)", m.group(1)):
                mm = re.fullmatch(DTS_PINCTRL_LABEL, ref.lower())
                if mm:
                    pin = f"P{mm.group('port').upper()}{int(mm.group('num'))}"
                    pins[pin] = _entry(pin, f"{mm.group('inst')}_{mm.group('line')}".upper(), None, None, "dts")
            continue
        for mm in re.finditer(r"NRF_PSEL\(\s*(\w+)\s*,\s*(\d)\s*,\s*(\d+)\s*\)", stmt):
            kind, _, line = mm.group(1).partition("_")
            inst = next(filter(None, (_dts_instance(s["name"], kind) for s in reversed(stack))), None)
            func = f"{inst.upper()}_{line}" if inst and line else mm.group(1)
            pin = f"P{mm.group(2)}.{int(mm.group(3))}"
            pins[pin] = _entry(pin, func, None, None, "dts")
    return {"mcu": None, "pins": pins}


def _read_json(text: str, name: str) -> dict:
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"{name} is not valid JSON: {e}") from None
    if not isinstance(d, dict) or not isinstance(d.get("pins"), dict):
        raise TypeError(f"{name}: expected {{\"mcu\": ..., \"pins\": {{pin: {{function, label, pull}}}}}}")
    mcu = d.get("mcu")
    if mcu is not None and not isinstance(mcu, str):
        raise TypeError(f"{name}: mcu must be text")
    hz = d.get("sysclk_hz")
    if hz is not None and (isinstance(hz, bool) or not isinstance(hz, int) or not 1_000 <= hz <= 2_000_000_000):
        raise ValueError(f"{name}: sysclk_hz must be the core clock in Hz (a whole number), got {hz!r}")
    clocks = {k: d[k] for k in sorted(stm32_clocks.KEYS) if d.get(k) is not None}
    for k, v in clocks.items():
        if isinstance(v, bool) or not isinstance(v, int) or (v not in stm32_clocks.APB_PRESCALERS if "prescaler" in k else not 1_000 <= v <= 2_000_000_000):
            raise ValueError(f"{name}: {k} must be {f'one of {stm32_clocks.APB_PRESCALERS}' if 'prescaler' in k else 'the clock of the timers on that bus in Hz'}, got {v!r}")
    pins = {}
    for raw, v in d["pins"].items():
        pin = pin_name(raw)
        if pin is None:
            raise ValueError(f"{name}: {raw!r} is not a GPIO pin name (PA5, P0.13, GPIO8)")
        if not isinstance(v, dict):
            raise TypeError(f"{name}: pin {raw} must be {{function, label, pull}}")
        unknown = set(v) - {"function", "label", "pull"}
        if unknown:
            raise KeyError(f"{name}: pin {raw}: unknown keys {sorted(unknown)}")
        pins[pin] = _entry(pin, v.get("function"), v.get("label"), v.get("pull"), name)
    return {"mcu": mcu, "pins": pins, **({"sysclk_hz": hz} if hz else {}), **clocks}


def read_firmware(path: str) -> dict:
    """The pin map of a firmware project: a .ioc, .overlay / .dts or pins.json file, or a folder
    holding one (searched in that order)."""
    p = Path(path)
    if p.is_dir():
        found = [f for suf in FW_SUFFIXES for f in sorted(p.rglob(f"*{suf}"))
                 if suf != ".json" or f.name == "pins.json"]
        if not found:
            raise FileNotFoundError(f"No firmware pin file (.ioc, pins.json, .overlay, .dts) under {p}")
        p = found[0]
    if not p.is_file():
        raise FileNotFoundError(f"No firmware file at {p}")
    if p.suffix.lower() not in FW_SUFFIXES:
        raise ValueError(f"{p.name}: firmware pins are read from {FW_SUFFIXES}")
    text = p.read_text(encoding="utf-8", errors="replace")
    if p.suffix.lower() == ".ioc":
        out = _read_ioc(text)
    elif p.suffix.lower() == ".json":
        out = _read_json(text, p.name)
    else:
        out = _read_dts(text)
    out["source"] = str(p)
    return out


# ----------------------------------------------------------------------------- the board
def _ground(net: str) -> bool:
    from ..checks.design_check import _GROUNDS
    n = net.lstrip("/").upper()
    return n in _GROUNDS or n.startswith("GND")


def _head(ref: str) -> str:
    return "".join(ch for ch in ref if ch.isalpha()).upper()


def p_channel(info: dict) -> bool | None:
    """A part of parts_and_nets that is a P-channel FET or a PNP: on while its gate or base is low. Told by the symbol's
    description, which every transistor of KiCad's library has, else by its names; None when neither says."""
    said = f"{(info.get('fields') or {}).get('Description', '')} {info.get('description', '')}"
    kind = re.compile(r"(?<![A-Z])(?:([PN])-?(?:CH(?:AN)?(?:NEL)?|MOS(?:FET)?)|(PNP|NPN))(?![A-Z])", re.I)
    m = kind.search(said) or kind.search(f"{info.get('lib', '')} {info.get('value', '')}".replace("_", " "))
    return (m[1] or m[2])[0].upper() == "P" if m else None


class _Sch:
    """fitted: only what is on the built board, for a simulation of it. Parts marked "do not populate" connect nothing there,
    but a connector's or test point's pads are there to be used all the same."""
    head, ground = staticmethod(_head), staticmethod(_ground)

    def __init__(self, schematic: str, mcu: str | None, fitted: bool = False):
        from ..sch.netlist import parts_and_nets
        from ..checks.signals import SUPPLY_NAME
        self.schematic = schematic
        self.parts, knets = parts_and_nets(schematic)
        if fitted:
            self.parts = {r: info for r, info in self.parts.items() if not info.get("dnp") or _head(r) in (*CONNECTOR_PREFIXES, "TP")}
        self.nets = {n.lstrip("/"): [(r, p) for r, p, _ in pins if not fitted or r in self.parts] for n, pins in knets.items()}
        self.supply_name = SUPPLY_NAME
        gp = {r: {pin_name(d.get("name")): (num, d.get("net", "").lstrip("/"))
                  for num, d in info.get("pins", {}).items() if pin_name(d.get("name"))}
              for r, info in self.parts.items() if not r.startswith("#")}
        if mcu is not None:
            if mcu not in self.parts:
                raise KeyError(f"no part {mcu!r} in the schematic")
            self.mcu = mcu
        else:
            cands = sorted(((len(v), r) for r, v in gp.items() if len(v) >= MIN_GPIO_PINS), reverse=True)
            if not cands:
                raise ValueError("no microcontroller found (no part with GPIO-named pins); give mcu=<ref>")
            if len(cands) > 1 and cands[0][0] == cands[1][0]:
                raise ValueError(f"more than one microcontroller ({cands[0][1]}, {cands[1][1]}): give mcu=<ref>")
            self.mcu = cands[0][1]
        self.gpio = gp.get(self.mcu, {})           # PA5 -> (pin number, net)
        info = self.parts[self.mcu]
        self.part_names = [str(info.get("value", "")), str(info.get("lib", "")).split(":")[-1]]
        if not any(renode_cpu(n) or chip_for(n) for n in self.part_names):        # a radio module: its text says which chip is in it
            said = f"{(info.get('fields') or {}).get('Description', '')} {info.get('description', '')}"
            inside = {c: w for w in re.findall(r"[A-Za-z]+\d\w{3,}", said) if (c := renode_cpu(w))}
            if len(inside) == 1:
                self.part_names += inside.values()

    def pin(self, ref, num) -> dict:
        return self.parts.get(ref, {}).get("pins", {}).get(num, {})

    def others(self, net, num):
        return [(r, p) for r, p in self.nets.get(net, []) if not (r == self.mcu and p == num)]

    def wired(self, net, num) -> bool:
        return bool(net) and not net.startswith("unconnected-") and bool(self.others(net, num))

    def supply(self, net) -> bool:
        if _ground(net) or self.supply_name.search(net.rsplit("/", 1)[-1]):
            return True
        return any(self.pin(r, p).get("type") in ("power_in", "power_out") for r, p in self.nets.get(net, []))

    def two_pin(self, ref):
        ps = self.parts.get(ref, {}).get("pins", {})
        return [d.get("net", "").lstrip("/") for d in ps.values()] if len(ps) == 2 else None

    def through_r(self, net):
        """net, plus the far side of each resistor on it: the nets a part 'on this pin' may sit on."""
        out = [(net, None)]
        for r, _ in self.nets.get(net, []):
            ns = self.two_pin(r)
            if _head(r) == "R" and ns and net in ns and ns[0] != ns[1]:
                other = ns[1] if ns[0] == net else ns[0]
                if not self.supply(other):
                    out.append((other, r))
        return out


def _same_chip(fw: str, names) -> bool:
    a = re.split(r"[-/ ]", fw.strip())[0]
    for s in names:
        b = re.split(r"[-/ ]", s.strip())[0]
        if b and len(a) == len(b) and all(x.upper() == y.upper() or x == "x" or y == "x" for x, y in zip(a, b)):
            return True
    return False


def _norm(name: str) -> str:
    return name.rsplit("/", 1)[-1].upper()


def check_pins(S: _Sch, fw: dict) -> dict:
    findings, warnings, unknown = [], [], []
    if fw.get("mcu"):
        if not _same_chip(fw["mcu"], S.part_names):
            findings.append({"check": "mcu", "pin": None, "ok": False, "value": fw["mcu"], "limit": S.part_names[0],
                             "why": f"firmware is for {fw['mcu']}; {S.mcu} on the board is {S.part_names[0]}"})
    else:
        unknown.append({"check": "mcu", "why": "the firmware file does not name its chip: not compared"})
    by_net = {}
    for p, (num, net) in S.gpio.items():
        if S.wired(net, num):
            by_net.setdefault(_norm(net), []).append(p)
    for pin, d in sorted(fw["pins"].items()):
        if pin not in S.gpio:
            findings.append({"check": "pin", "pin": pin, "ok": False,
                             "why": f"firmware uses {pin}; {S.mcu} ({S.part_names[0]}) has no such pin"})
            continue
        num, net = S.gpio[pin]
        if not S.wired(net, num):
            findings.append({"check": "unwired", "pin": pin, "ok": False,
                             "why": f"firmware uses {pin} ({d['function']}); on the board {S.mcu}.{num} goes nowhere"})
            continue
        if d["label"] and _norm(d["label"]) != _norm(net):
            elsewhere = [p for p in by_net.get(_norm(d["label"]), []) if p != pin]
            if elsewhere:
                findings.append({"check": "label", "pin": pin, "pins": [pin] + elsewhere, "ok": False,
                                 "why": f"firmware calls {pin} {d['label']}; the board wires {d['label']} to "
                                        f"{', '.join(elsewhere)} and {pin} to {net}"})
            elif not net.startswith("Net-("):
                warnings.append({"check": "label", "pin": pin, "why": f"firmware calls {pin} {d['label']}; its net is {net}"})
        others = S.others(net, num)
        if d["role"]:
            cls = _bus_class(d["role"][0])
            bad = CONTRA.get((cls, d["role"][1]), set())
            for r, p in others:
                pd = S.pin(r, p)
                toks = re.split(r"[/\s()]+", re.sub(r"[~_]\{|\}", "", str(pd.get("name", ""))).upper())
                lines = {FAR_LINE[t] for t in toks if t in FAR_LINE}
                # a transceiver names its TXD from the MCU's side: the pin's type tells
                agrees = cls == "UART" and pd.get("type") in {"TX": ("input",), "RX": DRIVER_TYPES}.get(d["role"][1], ())
                against = cls == "UART" and lines and pd.get("type") in {"TX": DRIVER_TYPES, "RX": ("input",)}.get(d["role"][1], ())
                if lines & bad and d["role"][1] not in lines and not agrees or against:        # "SDA/SDI/SDO" is both
                    findings.append({"check": "role", "pin": pin, "ok": False, "part": f"{r}.{p}",
                                     "why": f"{pin} is {d['role'][0]}_{d['role'][1]} in firmware and meets "
                                            f"{r}.{p} ({pd.get('name')}) on {net}"})
        if d["dir"] == "out":
            drv = [f"{r}.{p}" for r, p in others if S.pin(r, p).get("type") in DRIVER_TYPES]
            if drv:
                findings.append({"check": "contention", "pin": pin, "ok": False,
                                 "why": f"firmware drives {pin} as an output; {', '.join(drv)} also drive {net}"})
        if d["dir"] == "in" and not d["pull"]:
            drv = [r for r, p in others if S.pin(r, p).get("type") in DRIVER_TYPES]
            pulled = [r for r, _ in S.nets.get(net, []) if _head(r) == "R" and S.two_pin(r)
                      and any(S.supply(n) for n in S.two_pin(r) if n != net)]
            conn = [r for r, _ in others if _head(r) in CONNECTOR_PREFIXES]
            if not drv and not pulled and not conn:
                warnings.append({"check": "floating", "pin": pin,
                                 "why": f"{pin} is an input with nothing driving or pulling {net} (set a pull in firmware or fit a resistor)"})
    for p, (num, net) in sorted(S.gpio.items()):
        if p not in fw["pins"] and S.wired(net, num) and not S.supply(net):
            warnings.append({"check": "unused", "pin": p, "why": f"{p} is wired to {net} but the firmware never sets it up"})
    from ..sch.netlist import pin_alternates
    has = fw_pin_rules.functions(S, pin_alternates(S.schematic, str(S.parts[S.mcu].get("lib", ""))))
    for all_of, more in zip((findings, warnings, unknown), fw_pin_rules.check(S, fw, has, *_leds_buttons(S, lambda p: p))):
        all_of += more
    why = None if fw["pins"] else "the firmware's pin file sets up no pins"
    return {**verdict(findings, why), "mcu": S.mcu, "findings": findings, "warnings": warnings, "unknown": unknown}


@mcp.tool()
def check_firmware_pins(schematic: str, firmware: str, mcu: str | None = None) -> dict:
    """Do the firmware's pins match the board? firmware: a CubeMX .ioc, a Zephyr .overlay/.dts, a
    pins.json ({mcu, sysclk_hz, pins: {PA5: {function, label, pull}}}) or a folder holding one. Fails on the
    wrong chip, a pin the chip lacks, a used pin wired nowhere, swapped pins (firmware's label is a
    net on another pin), crossed bus lines (SCL-SDA, TX-TXD, MOSI-DO), an output on a driven net or a button, an LED on an input,
    a function that the chip hasn't got on that pin (from the maker's data; what that doesn't know is in `unknown` by name) or a bus
    line on two pins, a pull against the button, a clock above the chip's; warns on
    floating inputs, wired pins never set up, labels unlike the net. passed is None, with why, when the
    file sets up no pins. mcu: the MCU's ref if not
    found by itself."""
    fw = read_firmware(firmware)
    return check_pins(_Sch(schematic, mcu), fw)


# ----------------------------------------------------------------------------- Renode
def renode_cpu(part: str) -> str | None:
    """The CPU file for a part name, or None: Renode's (platforms/cpus/<name>.repl) or one of chip_platforms."""
    for pat, f in RENODE_CPUS:
        if re.match(pat, str(part).strip(), re.I):
            return f
    return None


@mcp.tool()
def list_renode_models(part: str | None = None) -> dict:
    """What a Renode simulation of a board (export_renode, run_firmware) can hold, to ask before
    choosing parts: the MCUs it runs (each Renode CPU file, the part numbers it takes, its I2C / SPI
    controllers) and the I2C / SPI parts with a Renode model or a shipped register table (tables in a
    project's register_tables/ folder count too, on that project's board). part: one part number to
    look up instead: the CPU file of an MCU, or the Renode classes / register table a bus part gets,
    or why it gets none."""
    from .renode_parts import catalogue, controllers, load_register_tables, match_part, match_table, _tokens

    def ctrls(cpu):
        c = controllers(cpu) or {}
        return {k: sorted(n for n, b in c.items() if k in b.split()) for k in ("i2c", "spi")}

    tables = load_register_tables()
    if part is not None:
        info = {"value": part, "fields": {}}
        cpu = renode_cpu(part)
        tok, classes, why = match_part(info)
        out = {"part": part, "mcu": cpu and {"cpu": cpu, **ctrls(cpu)}, "renode_classes": classes or []}
        if tok is None and why is None:
            t, why = match_table(info, tables)
            out["register_table"] = t and {"part": t["table"]["part"], "path": t["path"], "maker": t["maker"],
                                           "datasheet": t["table"]["datasheet"], "bus": t["table"]["bus"]}
        if not (cpu or classes or out.get("register_table") or why):
            why = "no Renode CPU file, Renode class or shipped register table has this part number"
        if why:
            out["why"] = why
        return out
    cls = catalogue()["classes"]
    return {"mcus": [{"cpu": f, "part_numbers": pat, **ctrls(f)} for pat, f in RENODE_CPUS],
            "mcu_families": RENODE_FAMILIES,
            "renode_classes": [{"part": t, "classes": cs, "bus": sorted({b for c in cs for b in cls[c]["bus"]})}
                               for t, cs in sorted(_tokens().items())],
            "register_tables": [{"part": e["table"]["part"], "parts": e["table"]["parts"],
                                 "order_codes": e["table"]["order_codes"], "bus": e["table"]["bus"], "maker": e["maker"],
                                 "datasheet": e["table"]["datasheet"]} for e in tables.values()]}


def _renode_port(pin: str):
    m = re.fullmatch(r"P([A-K])(\d+)", pin)
    if m:
        return f"gpioPort{m.group(1)}", int(m.group(2))
    m = re.fullmatch(r"P(\d)\.(\d+)", pin)
    if m:
        return f"gpio{m.group(1)}", int(m.group(2))
    return None


def _renode_uart(inst: str, cpu: str) -> str:
    if cpu.startswith("nrf"):
        return "uart" + re.sub(r"\D", "", inst)
    return inst.lower()


def _ident(ref: str) -> str:
    return re.sub(r"\W", "_", ref)


def _switch_far(info: dict, p: str) -> str | None:
    """For pin p of a part with more pins than a switch (a thumbstick with its push switch on SW_A /
    SW_B, an encoder's S1 / S2): the net on the switch's other side, when the part's switch pins are wired to
    exactly two nets and p is one of those pins; else None. A real switch often has two terminals to a contact:
    both wired, or one left open."""
    ps = info.get("pins", {})
    in_switch = "SWITCH" in str(info.get("lib", "")).upper()

    def sw(name):
        n = str(name).upper().replace("~{", "").replace("}", "")
        return SWITCH_PIN.match(n) or (in_switch and SWITCH_PIN_IN_SWITCH_PART.match(n))
    nets = {q: str(d.get("net") or "").lstrip("/") for q, d in ps.items() if sw(d.get("name", ""))}
    wired = {n for n in nets.values() if n and not n.startswith("unconnected-(")}
    if len(wired) != 2 or nets.get(p) not in wired:       # one net: no switch (a buck's SW)
        return None
    if len(nets) != 2 and not all(SWITCH_PIN.match(str(ps[q]["name"]).upper()) for q in nets):
        return None                                       # S1 to S4 are an analog switch's channels, not one contact's terminals
    return next(n for n in wired if n != nets[p])


def _leds_buttons(S: _Sch, place=_renode_port):
    """(LEDs, buttons) on the MCU's pins. place(pin): None for a pin the simulator hasn't got."""
    leds, buttons = {}, {}
    for pin, (num, net) in S.gpio.items():
        if not S.wired(net, num) or place(pin) is None:
            continue
        for n, via in S.through_r(net):
            for r, p in S.nets.get(n, []):
                info = S.parts.get(r, {})
                ps = info.get("pins", {})
                if r == S.mcu or len(ps) < 2:
                    continue
                lib = str(info.get("lib", "")).upper()
                here = ps[p].get("name", "")
                if len(ps) == 2:
                    far = next(d.get("net", "").lstrip("/") for q, d in ps.items() if q != p)
                    switch = _head(r) in SWITCH_PREFIXES or "SWITCH" in lib
                else:
                    far = None if _head(r) in CONNECTOR_PREFIXES else _switch_far(info, p)
                    switch = far is not None
                if len(ps) == 2 and ("LED" in lib or _head(r).startswith("LED")):
                    if here.upper() in ("A", "K"):
                        leds[r] = {"pin": pin, "active": "high" if here.upper() == "A" else "low", "via": via}
                elif switch:
                    if _ground(far):
                        buttons[r] = {"pin": pin, "pressed": "low", "via": via}
                    elif S.supply(far):
                        buttons[r] = {"pin": pin, "pressed": "high", "via": via}
    return leds, buttons


@mcp.tool()
def export_renode(schematic: str, out_dir: str, firmware: str | None = None, elf: str | None = None,
                  mcu: str | None = None, register_tables: str | list[str] | None = None,
                  chips: str | list[str] | None = None) -> dict:
    """Write a Renode simulation of this board: out_dir/board.repl (the chip's Renode CPU file, the
    board's LEDs and buttons on their pins with polarity from the schematic, a switch inside another
    part on pins named SW_* as a button too, I2C/SPI parts Renode models at their strap address) and
    board.resc (load it, load elf, hold each input the firmware pulls up or down and nothing drives
    at that level, as Renode applies no pulls; a terminal on each UART the firmware uses).
    Run: renode <out_dir>/board.resc. firmware: its pin file (as check_firmware_pins), for the
    UARTs, pulls and the bus parts and peripherals listed in not_modelled.
    `clock`: what isn't known of the clocks of an STM32's SysTick and timers, and the rate they run at instead.
    Also returns, from the board alone, uart_connectors {uart: {TX/RX: [connector pins]}}: the
    UARTs whose lines reach a connector (the header a firmware's console must use).
    Chips: STM32F0 (F030/F042/F072), STM32F103, STM32F4 (F401/F405/F407/F411/F412/F429/F439),
    STM32F746, STM32F777, STM32H753, STM32L072, nRF52840, nRF52833, nRF54L15; others fail. Modelled on these: GPIO
    (LEDs, buttons), UART, I2C/SPI with the parts Renode has models for, timers; ADC inputs on
    STM32F0 and nRF52; on the nRF chips the radio too, with Bluetooth's encryption (a second device: run_firmware's peer); USB on STM32F042 / F072 with a simulated host (usb: its name). DAC and the like (a
    CPU file's Tags) are not, and land in not_modelled.
    An I2C/SPI part Renode has no class for is still simulated when a register table (JSON written
    from its datasheet; format in kicad_mcp/datasheets/renode_stub.py) matches its part number: its model is
    generated into out_dir/<Part>Stub.cs and attached at its I2C address (I2C_ADDR field, else the
    table's i2c_address plus its straps) or SPI chip select; its `attached` entry says
    model='register_table' with the table's path and datasheet link. One part number in two makers'
    tables goes by the maker the part's Datasheet link or Manufacturer field names. Tables: shipped
    (kicad_mcp/data/register_tables; list(renode_models={}) lists them with what else can be
    simulated), the project's register_tables/ folder, then register_tables (a .json file or folder,
    or a list of them); later ones replace earlier ones for the same part.
    chips: the chip.json (or its folder) of each chip of the user's own on the board, written in Verilog
    (check_own_chip): Verilator compiles it and it runs as the part of that part number, on SPI and on plain
    pins. Only chips named here are used, as compiling and running one runs its code on this computer."""
    return _export(_Sch(schematic, mcu, fitted=True), schematic, out_dir, firmware, elf, register_tables, chips)


def _cpu_texts(cpu: str) -> list[str] | None:
    """The text of Renode's platforms/cpus/<cpu>.repl and every file it uses, or None when Renode
    or that file isn't found."""
    if own := chip_platforms.source(cpu):
        return [own.read_text(encoding="utf-8")]
    try:
        root = renode_root()
    except FileNotFoundError:
        return None
    if not (root / "platforms" / "cpus" / f"{cpu}.repl").is_file():
        return None
    texts, todo, seen = [], [root / "platforms" / "cpus" / f"{cpu}.repl"], set()
    while todo:
        f = todo.pop()
        if f in seen or not f.is_file():
            continue
        seen.add(f)
        text = f.read_text(encoding="utf-8", errors="replace")
        texts.append(text)
        for u in re.findall(r'^using\s+"([^"]+)"', text, re.M):
            todo.append((root / u) if u.startswith("platforms") else (f.parent / u))
    return texts


def _cpu_file(cpu: str) -> tuple[set, set] | None:
    """(peripheral names, tag words) of Renode's platforms/cpus/<cpu>.repl and the files it uses,
    or None when Renode or that file isn't found."""
    texts = _cpu_texts(cpu)
    if texts is None:
        return None
    names, tags = set(), set()
    for text in texts:
        names |= {m.lower() for m in re.findall(r"^(\w+):", text, re.M)}
        for t in re.findall(r'Tag\s*<[^>]*>\s*"([^"]*)"', text):
            tags |= {w.upper() for w in re.split(r"\W+", t) if w}
    return names, tags


def renode_bases(cpu: str) -> dict:
    """{peripheral name: (type, base address)} from Renode's CPU file for cpu: gpioPortA ->
    ('GPIOPort.STM32_GPIOPort', 0x48000000). Empty when Renode or the file isn't found."""
    out = {}
    for text in reversed(_cpu_texts(cpu) or []):        # the including file is read last: its lines win
        for name, typ, addr in re.findall(r"^(\w+):\s*([\w.]+)\s*@\s*sysbus\s*<?\s*(0x[0-9A-Fa-f]+)", text, re.M):
            out[name] = (typ, int(addr, 16))
    return out


def _mon_path(path) -> str:
    """A file argument for Renode's monitor: forward slashes, spaces escaped (it can't take a quoted @path)."""
    return "@" + Path(path).resolve().as_posix().replace(" ", "\\ ")


def _tagged(fw: dict, cpu: str) -> list[str]:
    """The firmware's peripherals that Renode's CPU file only Tags (USB on STM32F0): not simulated."""
    if not fw["pins"]:
        return []
    if (got := _cpu_file(cpu)) is None:
        return [f"Renode's {cpu} CPU file was not found, so not checked: which of the firmware's peripherals it has a model of"]
    names, tags = got
    used: dict = {}
    for pin, d in sorted(fw["pins"].items()):
        base = re.sub(r"\d+$", "", d["function"].split("_")[0].upper())
        if base in tags and not any(n.startswith(base.lower()) for n in names):
            used.setdefault(base, []).append(pin)
    return [f"{b} ({', '.join(pins)}): Renode's {cpu} CPU file only tags it (no model); the firmware's {b} is not simulated"
            for b, pins in sorted(used.items())]


def _clocks(fw: dict, cpu: str, part: str) -> tuple[int | None, dict[str, int], list[str]]:
    """(SysTick's Hz, {timer: Hz}, what isn't known of them) for the board's file; no Hz: Renode's own stays."""
    from .bench import repl_info
    systick = fw.get("sysclk_hz") or RENODE_SYSTICK.get(cpu)
    if not cpu.startswith("stm32") or cpu.startswith("stm32h7"):        # an H7's follow its clock registers in Renode
        return systick, {}, []
    try:
        has = repl_info(cpu)["periph"]
    except FileNotFoundError:
        has = {}
    timers = {n: d["addr"] for n, d in has.items() if d["type"] == "Timers.STM32_Timer"}
    if not timers:
        return systick, {}, ["timers: Renode's file for this chip was not found when this was written, so their clock is not set: they run at Renode's own, mostly 10 MHz"]
    said = []
    if not fw.get("sysclk_hz"):
        systick = systick or int(has.get("nvic", {}).get("props", {}).get("systickFrequency", "0").replace("_", "")) or None
        if not systick:
            return None, {}, ["timers and SysTick: the firmware's pin file doesn't give the chip's clock (sysclk_hz), so both run at Renode's own rates"]
        said = [f"timers and SysTick: the firmware's pin file doesn't give the chip's clock (sysclk_hz): they run as if the core had {systick / 1e6:g} MHz"]
    hz, assumed = stm32_clocks.of_timers(fw, part, systick, timers)
    return systick, hz, said or assumed


def _held(S: _Sch, fw: dict, driven: set) -> dict:
    """Firmware inputs pulled up or down (in firmware, or by one resistor to a rail) that nothing in
    the model drives: {pin: level}. Renode applies no pulls, so they would read 0 whatever the pull.
    An open-drain output on the net (a fault line) is taken as released, as it is while its part has nothing to say."""
    held = {}
    for pin, d in sorted(fw["pins"].items()):
        if d["dir"] != "in" or pin not in S.gpio or _renode_port(pin) is None or _renode_port(pin) in driven:
            continue
        num, net = S.gpio[pin]
        if any(S.pin(r, p).get("type") in DRIVER_TYPES and S.pin(r, p)["type"] not in RELEASED_TYPES for r, p in S.others(net, num)):
            continue
        if d["pull"]:
            held[pin] = d["pull"] == "up"
            continue
        rails = {not _ground(o) for r, _ in S.nets.get(net, []) if _head(r) == "R" and S.two_pin(r)
                 for o in S.two_pin(r) if o != net and S.supply(o)}
        if len(rails) == 1 and net:
            held[pin] = rails.pop()
    return held


def _outputs(S: _Sch, fw: dict, leds: dict) -> list[str]:
    """The pins whose level is worth telling: the firmware's plain outputs, or without a pin file every wired pin. An LED's is in `leds`."""
    pins = [p for p, d in fw["pins"].items() if d["dir"] == "out" and p in S.gpio] or [p for p, (num, net) in S.gpio.items() if S.wired(net, num)]
    return sorted(p for p in pins if _renode_port(p) and p not in {d["pin"] for d in leds.values()})


def _export(S: _Sch, schematic: str, out_dir: str, firmware: str | None, elf: str | None,
            register_tables: str | list[str] | None = None, chips: str | list[str] | None = None) -> dict:
    part = next((n for n in S.part_names if renode_cpu(n)), None)
    if part is None:
        raise ValueError(f"Renode has no CPU file for {S.mcu} ({S.part_names[0]}); supported here: {RENODE_FAMILIES}")
    cpu = renode_cpu(part)
    fw = read_firmware(firmware) if firmware else {"mcu": None, "pins": {}}
    leds, buttons = _leds_buttons(S)
    lines = [f"// {Path(schematic).stem}: generated by kicad-mcp export_renode from the schematic",
             f'using "{f"./{cpu}.repl" if chip_platforms.source(cpu) else f"platforms/cpus/{cpu}.repl"}"', ""]
    if cpu == "stm32f103":                      # PAout(5) = 1 and the like: a Cortex-M3 has them, this platform file not
        lines += ["bitbandPeripherals: Miscellaneous.BitBanding @ sysbus <0x42000000, +0x2000000>", "    peripheralBase: 0x40000000", ""]
    if cpu == "stm32f0":                        # Renode leaves this file's memories to its boards
        size = limits_of(part) or {"flash": 256 * 1024, "ram": 32 * 1024}       # else the largest F0's
        lines += ["flash: Memory.MappedMemory @ sysbus 0x08000000", f"    size: {size['flash']:#x}", "",
                  "sram: Memory.MappedMemory @ sysbus 0x20000000", f"    size: {size['ram']:#x}", ""]
    ports: dict = {}
    for ref, d in sorted(leds.items()):
        port, n = _renode_port(d["pin"])
        lines.append(f"{_ident(ref)}: Miscellaneous.LED @ {port} {n}")
        if d["active"] == "low":
            lines.append("    invert: true")
        lines.append("")
        ports.setdefault(port, []).append((n, f"{_ident(ref)}@0"))
        d.update(port=port, line=n)
        # an F1's port in Renode takes no signal from a timer, so the LED hangs on the timer itself, where the pin file names the channel
        if cpu == "stm32f103" and (m := re.fullmatch(r"TIM(\d+)_CH(\d)", (fw["pins"].get(d["pin"]) or {}).get("function", "").upper())):
            lines += [f"timer{m[1]}:", f"    {int(m[2]) - 1} -> {_ident(ref)}@0", ""]
            d["timer"] = m[0]
    for ref, d in sorted(buttons.items()):
        port, n = _renode_port(d["pin"])
        lines.append(f"{_ident(ref)}: Miscellaneous.Button @ {port} {n}")
        if d["pressed"] == "low":
            lines.append("    invert: true")
        lines.append(f"    -> {port}@{n}")
        lines.append("")
        d.update(port=port, line=n)
    from ..silicon.renode import load_chips
    from .renode_parts import renode_parts
    own = load_chips(chips)
    rp = renode_parts(schematic, S.mcu, firmware, cpu, register_tables, own)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if chip_platforms.source(cpu):
        chip_platforms.write(cpu, out)
    includes = chip_platforms.code(cpu) + _table_models(rp["attached"], out) + _chip_models(rp, own, out)
    includes += sorted({d["code"] for d in rp["attached"] if "screen" in d})
    usb = usb_overlay.overlay(cpu, fw["pins"], [p for p, (num, net) in S.gpio.items() if S.wired(net, num)],
                              [d["name"] for num, d in S.parts[S.mcu].get("pins", {}).items() if d.get("name") in ("D+", "D-") and S.wired(d.get("net", "").lstrip("/"), num)])
    if usb:
        lines += usb["lines"]
        includes += usb["includes"]
    lines += rp["lines"]
    for port, conns in rp["gpio"].items():
        ports.setdefault(port, []).extend(map(tuple, conns))       # as the LEDs', which they are sorted with
    for port, conns in sorted(ports.items()):
        lines.append(f"{port}:")
        lines += [f"    {n} -> {' | '.join(sorted(t for m, t in conns if m == n))}" for n in sorted({n for n, _ in conns})]
        lines.append("")
    systick, timers, assumed = _clocks(fw, cpu, part)
    if cpu[:7] in CLOCK_TREE:
        from .bench_worker import _crystal
        fitted, hz = _crystal(S, CLOCK_TREE[cpu[:7]]["pins"])
        if hz:
            lines += ["rcc:", f"    hseFrequency: {round(hz)}", ""]
        elif fitted:
            assumed = [*assumed, f"{fitted}: its value gives no frequency, so it is taken as {CLOCK_TREE[cpu[:7]]['hse'] // 10**6} MHz: write it there (16MHz)"]
    if systick:
        lines += ["nvic:", f"    systickFrequency: {systick}", ""]
        for t, hz in timers.items():
            lines += [f"{t}:", f"    frequency: {hz}", ""]
        if own:             # else Renode's processor does 100 million instructions a second, and pins move faster than any chip sees
            lines += ["cpu:", "    init:", f"        PerformanceInMips {max(1, systick // 1_000_000)}", ""]
    uarts = sorted({_renode_uart(d["role"][0], cpu) for d in fw["pins"].values()
                    if d["role"] and _bus_class(d["role"][0]) == "UART"})
    uart_pins = _uart_connectors(schematic, S, cpu)
    not_modelled = [f"{d['ref']}: {d['why']}" for d in rp["not_modelled"]] + rp["differs"]
    said = {d["ref"] for d in rp["not_modelled"]} | {d["ref"] for d in rp["attached"]}
    for pin, d in sorted(fw["pins"].items()):
        if not d["role"] or _bus_class(d["role"][0]) == "UART" or pin not in S.gpio:
            continue
        num, net = S.gpio[pin]
        for r, _ in S.others(net, num):
            if (_head(r) in ("R", "C", "L", "FB", "D", "TP") or _head(r) in CONNECTOR_PREFIXES or r.startswith("#")
                    or r in said):
                continue
            item = f"{r} ({S.parts[r].get('value', '')}) on {d['role'][0]}: no Renode model; the firmware will get no answer from it"
            if item not in not_modelled:
                not_modelled.append(item)
    not_modelled += [m for m in _tagged(fw, cpu) if not (usb and m.startswith("USB "))]
    if usb:
        not_modelled.append(usb_overlay.LIMITS)
    driven = {(m.group(1), int(m.group(2))) for m in re.finditer(r"->\s*(gpio\w*)@(\d+)", "\n".join(lines))}
    held = _held(S, fw, driven)
    repl = out / "board.repl"
    repl.write_text("\n".join(lines), encoding="utf-8")
    name = re.sub(r"\W", "_", Path(schematic).stem)
    resc = [f":name: {name}", ":description: generated by kicad-mcp export_renode", "", "using sysbus",
            *[f"include {_mon_path(c)}" for c in includes],      # compile the generated models before the board names them
            f'$name?="{name}"', "mach create $name", f"machine LoadPlatformDescription {_mon_path(repl)}"]
    resc += chip_platforms.ready(cpu, bool(usb))
    resc.append("sysbus LoadELF @" + str(elf).replace(" ", "\\ ") if elf else "# sysbus LoadELF @<path to your firmware .elf>")
    resc.append(RESET_VECTORS if elf else "# after it: " + RESET_VECTORS)
    resc += _hold_lines(held)
    resc += [f"showAnalyzer sysbus.{u}" for u in uarts]
    (out / "board.resc").write_text("\n".join(resc) + "\n", encoding="utf-8")
    resc_path = (out / "board.resc").resolve().as_posix()
    return {"repl": str(repl), "resc": str(out / "board.resc"), "cpu": cpu, "mcu": S.mcu, "systick_hz": systick, "clock": assumed,
            "leds": leds, "buttons": buttons, "outputs": _outputs(S, fw, leds), "held": held, "uarts": uarts, "uart_connectors": uart_pins,
            "attached": rp["attached"], "not_modelled": not_modelled, "includes": includes,
            "usb": usb_overlay.HOST if usb else None,
            "run": f'renode -e "include {_mon_path(resc_path)}"' if " " in resc_path else f"renode {resc_path}"}


def _table_models(attached: list, out: Path) -> list[str]:
    """Generate the Renode model of each part attached from a register table into out (once per
    table); note its file on the part's entry. Returns the files for the scripts to include, those of boardman's own models too."""
    from ..datasheets import renode_stub
    from .renode_parts import REGISTER_TABLE
    code: dict = {}
    for d in attached:
        if d.get("model") != REGISTER_TABLE:
            continue
        if d["table"] not in code:
            path = renode_stub.write_code(renode_stub.load(d["table"]), str(out))
            code[d["table"]] = Path(path).resolve().as_posix()
        d["code"] = code[d["table"]]
    return [*code.values(), *sorted({d["code"] for d in attached if "code" in d and d.get("model") != REGISTER_TABLE})]


def _chip_models(rp: dict, own: dict, out: Path) -> list[str]:
    """Write the Renode model of each of the user's own chips on the board into out; returns the files to include."""
    from ..silicon.renode import inputs, write_model
    used = {d["chip"] for d in rp["attached"] if "chip" in d}
    if unused := sorted(e["path"] for e in own.values() if e["path"] not in used):
        why = "; ".join(f"{d['ref']}: {d['why']}" for d in rp["not_modelled"])
        raise ValueError(f"no part on the board could be simulated as {', '.join(unused)}. Its part number must be the Value of a "
                         f"symbol there, wired to the microcontroller.{f' Parts left out: {why}' if why else ''}")
    for d in rp["attached"]:
        d.update({"inputs": inputs(e["chip"]) for e in own.values() if e["path"] == d.get("chip")})
    return [write_model(e["chip"], out).resolve().as_posix() for e in own.values()]


def _uart_connectors(schematic: str, S: _Sch, cpu: str) -> dict:
    """From the board alone: Renode UART name -> {TX/RX: [connector pins]} for each UART line whose
    MCU pin (by the symbol's alternate functions) reaches a connector, directly or through a resistor."""
    from .renode_parts import _mcu_roles
    out: dict = {}
    for num, roles in _mcu_roles(schematic, S, None).items():
        net = S.pin(S.mcu, num).get("net", "").lstrip("/")
        if not S.wired(net, num):
            continue
        at = sorted({f"{r}.{p}" for n, _ in S.through_r(net) for r, p in S.nets.get(n, [])
                     if _head(r) in CONNECTOR_PREFIXES})
        for inst, line in roles:
            if at and _bus_class(inst) == "UART" and line in ("TX", "RX"):
                out.setdefault(_renode_uart(inst, cpu), {}).setdefault(line, []).extend(at)
    return {u: {k: sorted(set(v)) for k, v in d.items()} for u, d in sorted(out.items())}


# Where the firmware's vector table is, Renode works out once, on the first start: after a reset of the firmware's own the
# core would read its stack pointer and first address from 0. So it is told to go back to the same place. (Cortex-M only.)
RESET_VECTORS = ("python \"_c = monitor.Machine['sysbus.cpu']; hasattr(_c, 'InitVectorTableOffset') and setattr(_c, "
                 "'InitVectorTableOffset', monitor.Machine.SystemBus.GetLookup(_c).FirstNotNullSectionAddress)\"")


def _lasting(cmd: str) -> str:
    """A monitor command that sets a pin, an ADC input or a button, as the same done through BOARD_PY; others as they are."""
    m = re.fullmatch(r"sysbus\.(\w+) OnGPIO (\d+) (true|false)", cmd)
    if m:
        return f'python "_pin({m[1]!r}, {m[2]}, {m[3] == "true"})"'
    m = re.fullmatch(r"sysbus\.(\w+) SetVoltage (\d+) (\d+)", cmd)
    if m:
        return f'python "_volts({m[1]!r}, {m[2]}, {m[3]})"'
    m = re.fullmatch(r"(sysbus\.\S+) (Press|Release)", cmd)
    return f'python "_btn({m[1]!r}, {m[2] == "Press"})"' if m else cmd


def _hold_lines(held: dict) -> list[str]:
    return [f"sysbus.{_renode_port(p)[0]} OnGPIO {_renode_port(p)[1]} {str(v).lower()}" for p, v in sorted(held.items())]


def renode_args(home: Path) -> list[str]:
    """Renode's arguments, with its configuration and history of commands in the folder `home`. By default all the user's Renodes
    share one history file: on Windows two that write it at once stop, and our commands would end up in it."""
    home = Path(home).resolve()
    home.mkdir(parents=True, exist_ok=True)
    (home / "config").write_text(f"[general]\nhistory-path = {(home / 'history').as_posix()}\n", encoding="utf-8")
    return [*RENODE_ARGS, "--config", str(home / "config")]


def watch_owner() -> str:
    """The monitor command with which a Renode ends when this process is gone, even killed in the middle of a run."""
    script = [ord(c) for c in str((Path(__file__).parents[1] / "data" / "renode" / "watch.py").resolve())]
    return f"python \"OWNER = {os.getpid()}; execfile(''.join(map(unichr, {script})))\""


def renode_exe() -> Path:
    """The Renode executable: the RENODE environment variable (the executable or its folder),
    else renode on PATH."""
    v = os.environ.get(RENODE_ENV)
    if v:
        p = Path(v)
        if p.is_dir():
            p = next((p / n for n in RENODE_EXES if (p / n).is_file()), p / RENODE_EXES[0])
        if p.is_file():
            return p
        raise FileNotFoundError(f"{RENODE_ENV}={v}: no Renode there (give renode's executable or its folder)")
    w = shutil.which("renode")
    if w:
        return Path(w)
    raise FileNotFoundError(f"Renode, which runs the firmware, isn't on this computer. {how_to_get('renode')}. One that is here already: set {RENODE_ENV} "
                            "to the program or its folder, or put it on PATH")


def renode_root(exe: Path | None = None) -> Path:
    """The folder with Renode's platforms/ (its chip and board files): beside the program, one above it (Windows: bin\\Renode.exe), or,
    when the program is a script that starts it from elsewhere (/usr/bin/renode of the .deb package), where that script says."""
    exe = Path(exe or renode_exe())
    real = exe.resolve()
    places = [*real.parents[:2], *exe.parents[:2], real.parent / "share" / "renode"]
    with open(real, "rb") as f:
        text = f.read(SCRIPT_BYTES)
    if text.startswith(b"#!") or real.suffix.lower() in (".bat", ".cmd"):
        for named in re.findall(r"""(?:[A-Za-z]:[\\/]|(?<![\w.])/)[^\s"'%$]+""", text.decode("utf-8", errors="replace")):
            places += Path(named).parents[:2]
    places.append(Path("/opt/renode"))
    for d in places:
        if (d / "platforms" / "cpus").is_dir():
            return d
    raise FileNotFoundError(f"Renode's platforms/cpus folder not found from {exe}: set {RENODE_ENV} to the renode program in Renode's own folder")


_IDENT = re.compile(r"[A-Za-z_]\w*")


def _inputs(inputs, ex: dict, seconds: float) -> list:
    """[(at, [monitor commands])] in time order, from run_firmware's inputs that need no pin of the
    MCU (press, release, uart, part, read), each checked as _event_lines checks it."""
    return [(t, cmds) for t, cmds, _ in _event_lines(inputs or [], None, ex, seconds)]


def _only_keys(x: dict, keys: tuple, w: str):
    bad = sorted(set(x) - set(keys))
    if bad:
        raise ValueError(f"{w}: unknown key(s) {bad}; allowed: {list(keys)}")


# What the board does to the MCU's pins, in Renode's Python: a reset of the chip clears it from the ports, so each is kept
# in _board to be done again after one.
BOARD_PY = '''from Antmicro.Renode.Peripherals.Sensor import IADCExtensions
_board = {}         # what the board does to the chip's pins: a reset of the chip clears it from the ports
def _btn(path, pressed):
    _board[path] = lambda: _btn(path, pressed)
    b = _m[path]
    if b.Pressed == pressed:        # so that its pin is told again
        b.Toggle()
    b.Toggle()
def _pin(port, n, level):
    _board[port, n] = lambda: _pin(port, n, level)
    _m['sysbus.' + port].OnGPIO(n, level)
def _volts(adc, microvolts, channel):
    _board[adc, channel] = lambda: _volts(adc, microvolts, channel)
    IADCExtensions.SetVoltage(_m['sysbus.' + adc], microvolts, channel)
'''

# IronPython run inside Renode (the monitor reads escapes in it: chr(10), not a backslash-n): every UART's bytes to uart_<name>.txt, each LED change (virtual
# time) to leds.txt, the virtual time reached to ran.txt
_TAP = 'python """\n' + BOARD_PY.replace('%', '%%') + '''
def _was_reset(m):
    for again in list(_board.values()):
        again()
monitor.Machine.MachineReset += _was_reset
from Antmicro.Renode.Peripherals.UART import IUART
_m = monitor.Machine
_files = []
def _open(p):
    f = open(p, 'wb')
    _files.append(f)
    return f
_counts = {}
def _uart_tap(f, name):
    _counts[name] = 0
    def h(c):
        f.write(bytes(bytearray([c])))
        f.flush()
        _counts[name] += 1
    return h
for _u in _m.GetPeripheralsOfType[IUART]():
    _u.CharReceived += _uart_tap(_open(%(dir)r + '/uart_' + _m.GetLocalName(_u) + '.txt'), _m.GetLocalName(_u))
_leds = _open(%(dir)r + '/leds.txt')
_events = _open(%(dir)r + '/events.txt')
_got = []
def _read(addr):
    _got.append(_m.SystemBus.ReadDoubleWord(addr))
def _mark(i):
    _events.write(('%%d %%r ' %% (i, _m.ElapsedVirtualTime.TimeElapsed.TotalSeconds)
                   + ' '.join(['%%s=%%d' %% kv for kv in _counts.items()] + ['@=%%d' %% v for v in _got]) + chr(10)).encode())
    del _got[:]
    _events.flush()
def _led_tap(name):
    def h(led, on):
        _leds.write(('%%r %%s %%d' %% (_m.ElapsedVirtualTime.TimeElapsed.TotalSeconds, name, on) + chr(10)).encode())
        _leds.flush()
    return h
for _name, _path in %(leds)r:
    _m[_path].StateChanged += _led_tap(_name)
_outputs = _open(%(dir)r + '/outputs.txt')
def _output_tap(pin):
    def h(level):
        _outputs.write(('%%r %%s %%d' %% (_m.ElapsedVirtualTime.TimeElapsed.TotalSeconds, pin, level) + chr(10)).encode())
        _outputs.flush()
    return h
for _pin_name, _port, _n in %(outputs)r:
    _m['sysbus.' + _port].Connections[_n].AddStateChangedHook(_output_tap(_pin_name))
"""
'''
# every bit that the firmware ever set in the RCC's enable registers, {offset: bits}: some chips' models don't give them back, an F1 has none.
# By watchpoints, as a peripheral takes one hook and an F0's RCC has boardman's own on it. Those and the monitor meet in `sys`
_RCC_TAP = '''python """
import sys
_rcc = []
def _rcc_tap(address, value):
    at = int(address) - %(rcc)d
    said = [at & ~3, int(value) << 8 * (at & 3)]
    if said != (_rcc or [None])[-1]:
        _rcc.append(said)
sys.tw_rcc = _rcc_tap
for _at in %(registers)r:
    for _width in (4, 2, 1):
        for _byte in range(0, 4, _width):
            monitor.Parse('sysbus AddWatchpointHook %%d %%d Write "import sys; sys.tw_rcc(address, value)"' %% (_at + _byte, _width))
"""
'''
# the chip as the run leaves it, for _after_run
_CHIP_DONE = '''python """
import json
_cpu = _m['sysbus.cpu']
_f = open(%(path)r, 'w')
_f.write(json.dumps({'registers': dict([(n, int(_m.SystemBus.ReadDoubleWord(a))) for n, a in %(registers)r]), 'rcc': _rcc,
                     'pc': int(str(_cpu.PC), 0), 'exception': int(str(_cpu.GetRegister(25)), 0) & 511}))
_f.close()
"""
'''
_USB_DONE = '''python """
_f = open(%(path)r, 'w')
_f.write(_m[%(host)r].Drain())
_f.close()
"""
'''
_DONE = '''python """
_f = open(%(dir)r + '/ran.txt', 'w')
_f.write(repr(_m.ElapsedVirtualTime.TimeElapsed.TotalSeconds))
_f.close()
if %(faults)r:
    _f = open(%(dir)r + '/fault.txt', 'w')
    _f.write(' '.join(str(_m.SystemBus.ReadDoubleWord(a)) for a in %(faults)r))
    _f.close()
for _f in _files:
    _f.close()
"""
'''


def _event_lines(inputs, S: _Sch | None, ex: dict, seconds: float, beside: Peer | None = None) -> list:
    """Each of run_firmware's inputs checked against the board, so a typo fails here and not as a
    silent Renode error: [(at, [monitor commands], the input)] in time order (inputs at the same
    time keep their order). S: the schematic, for the inputs on an MCU pin (adc, pin)."""
    if not isinstance(inputs, list):
        raise TypeError("inputs must be a list of {at, press|release|adc|pin|read|uart|part: ...}")
    parts: dict = {}
    pins = {}
    for a in ex.get("attached", []):
        parts.setdefault(a["ref"], []).append(a["path"])
        if "inputs" in a:                       # a chip of the user's own, whose pins go by their names on the symbol
            pins[a["ref"]] = a["inputs"]
    out = []
    for i, e in enumerate(inputs):
        w = f"inputs[{i}]"
        if not isinstance(e, dict) or "at" not in e:
            raise ValueError(f"{w}: give {{at, ...}}, got {e!r}")
        acts = [k for k in EVENT_ACTIONS if k in e]
        if len(acts) != 1:
            raise ValueError(f"{w}: give exactly one of {', '.join(EVENT_ACTIONS)}, got {sorted(e)}")
        act = acts[0]
        _only_keys(e, ("at", act) + EVENT_EXTRA.get(act, ()), w)
        t = e["at"]
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 <= t < seconds:
            raise ValueError(f"{w}: at must be a time in seconds in [0, {seconds}) (the run), got {t!r}")
        if act == "read":
            a = e[act]
            if isinstance(a, bool) or not isinstance(a, int) or not 0 <= a < 2 ** 32 or a % 4:
                raise ValueError(f"{w}: read takes a 32-bit word address (a multiple of 4), got {a!r}")
            cmds = [f'python "_read({a})"']
        elif act in ("press", "release"):
            ref = e[act]
            if ref not in ex["buttons"]:
                raise ValueError(f"{w}: {ref!r} is not a button on this board (buttons: {sorted(ex['buttons'])})")
            cmds = [f"sysbus.{ex['buttons'][ref]['port']}.{_ident(ref)} {act.capitalize()}"]
        elif act == "uart":
            known = sorted(set(ex["uarts"]) | set(ex.get("uart_connectors", {})) | ({ex["usb"]} if ex.get("usb") else set()))
            if not isinstance(e["uart"], str) or e["uart"] not in known:
                raise ValueError(f"{w}.uart: {e['uart']!r} is not a UART of this board's MCU ({known})")
            if ("text" in e) == ("hex" in e):
                raise ValueError(f"{w}: give text (the characters to type) or hex (the bytes, '0F A3 00')")
            try:
                data = e["text"].encode("utf-8") if "text" in e else bytes.fromhex(e["hex"])
            except (AttributeError, TypeError, ValueError):
                data = b""
            if not data:
                raise ValueError(f"{w}.{'text' if 'text' in e else 'hex'}: "
                                 + ("the characters to type" if "text" in e else f"bytes as hex ('0F A3 00'), got {e['hex']!r}"))
            cmds = [f"sysbus.{e['uart']} WriteChar {b}" for b in data]
        elif act == "usb":
            if not ex.get("usb"):
                raise ValueError(f"{w}: this board's machine has no simulated USB host")
            try:
                cmds = [f"sysbus.{ex['usb']} SendReport \"{usb_overlay.output_report(e['usb'])}\""]
            except (TypeError, ValueError) as err:
                raise ValueError(f"{w}.usb: an output report as hex bytes ('80'): {err}") from None
        elif act == "cable":
            if not isinstance(e["cable"], bool):
                raise ValueError(f"{w}.cable: true plugs the USB cable in, false pulls it out")
            if not (ex.get("usb") and (line := chip_platforms.cable(ex["cpu"], e["cable"]))):
                raise ValueError(f"{w}: " + ("the model of this board's MCU doesn't feel the USB cable's 5 V" if ex.get("usb") else "this board's machine has no simulated USB host"))
            cmds = [line]
        elif act in ("peer", "air"):
            if beside is None:
                raise ValueError(f"{w}: there is no second device: give run_firmware's peer")
            if act == "peer":
                if not isinstance(e["peer"], str) or not e["peer"].strip() or not e["peer"].isprintable():
                    raise ValueError(f"{w}.peer: a line for the second device" + (f" ({', '.join(beside.entry['takes'])})" if beside.entry else ""))
                cmds = beside.say(e["peer"], ex["machine"])
            else:
                if isinstance(e["air"], bool) or not isinstance(e["air"], (int, float)) or not 0 <= e["air"] <= 100:
                    raise ValueError(f"{w}.air: the packets that get lost, in percent")
                cmds = [f"{peers.AIR} LossPercent {float(e['air'])!r}"]
        elif act == "part":
            paths = parts.get(e["part"])
            if not paths:
                raise ValueError(f"{w}: {e['part']!r} is not a part Renode models on this board ({sorted(parts)})")
            if len(paths) != 1:
                raise ValueError(f"{w}: {e['part']} is several Renode models ({paths}): not supported")
            if not isinstance(e.get("set"), dict) or not e["set"]:
                raise ValueError(f"{w}.set: {{property: number}}")
            cmds = []
            for prop, v in e["set"].items():
                if not isinstance(prop, str) or not _IDENT.fullmatch(prop):
                    raise ValueError(f"{w}.set: {prop!r} is not a property name")
                if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
                    raise ValueError(f"{w}.set.{prop}: a number")
                if known := pins.get(e["part"]):
                    if (prop := pin_key(prop)) not in known:
                        raise ValueError(f"{w}.set: {e['part']} has no input {prop} that can be set (it has {', '.join(known)})")
                cmds.append(f"{paths[0]} {prop} {v!r}")
        else:   # adc, pin: a pin of the MCU
            pin = pin_name(e[act]) if S is not None else None
            if S is None or pin not in S.gpio or _renode_port(pin) is None:
                raise ValueError(f"{w}: {e[act]!r} is not a GPIO pin of "
                                 + (f"{S.mcu} ({S.part_names[0]})" if S is not None else "the MCU"))
            if act == "pin":
                level = e.get("level")
                if level not in (0, 1) or isinstance(level, bool):
                    raise ValueError(f"{w}: level must be 0 or 1, got {level!r}")
                port, n = _renode_port(pin)
                cmds = [f"sysbus.{port} OnGPIO {n} {str(bool(level)).lower()}"]
            else:
                own = chip_platforms.adc(ex["cpu"])
                if not own and ex["cpu"] not in RENODE_ADC:
                    raise ValueError(f"{w}: no ADC input can be set on {ex['cpu']} in Renode "
                                     f"(only on {', '.join(sorted([*RENODE_ADC, *(c for c in chip_platforms.index() if chip_platforms.adc(c))]))})")
                adc, vref, chans = (own[0], chip_platforms.SUPPLY, own[1]) if own else RENODE_ADC[ex["cpu"]]
                if pin not in chans:
                    raise ValueError(f"{w}: {pin} has no ADC input on {ex['cpu']} (ADC pins: {', '.join(chans)})")
                v = e.get("volts")
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= vref:
                    raise ValueError(f"{w}: volts must be in [0, {vref}] (the ADC reference), got {v!r}")
                cmds = [f"sysbus.{adc} SetPinVolts {chans[pin]} {float(v)!r}" if own else f"sysbus.{adc} SetVoltage {round(v * 1e6)} {chans[pin]}"]
        out.append((float(t), i, cmds, dict(e)))
    return [(t, cmds, e) for t, _, cmds, e in sorted(out, key=lambda x: (x[0], x[1]))]


def _looked_at(cpu: str, part: str, firmware: str | None, leds: dict, S=None) -> dict:
    """What run_firmware reads of an STM32 when the run ends: {registers: {name: address}, chip, pins, periph}. Empty for other chips."""
    from .bench import repl_info
    if not cpu.startswith("stm32"):
        return {}
    periph, chip = repl_info(cpu)["periph"], chip_of([part])
    fw = read_firmware(firmware) if firmware else {"pins": {}}
    counting = {n: d["addr"] for n, d in periph.items() if d["type"] == "Timers.STM32_Timer"}
    series = chip.facts["series"] if chip else ""
    settings = {f"RCC.{r}": rcc_address(series) + o for r, o in stm32_clocks.SETTINGS[series][0].items()} if series in stm32_clocks.SETTINGS else {}
    hse = None
    if settings and S is not None:
        from .bench_worker import _crystal
        hse = _crystal(S, stm32_clocks.HSE_PINS[series])[1]
    return {"registers": {"SysTick": 0xE000E010, **settings, **{f"{n}.CR1": at for n, at in counting.items()}, **stm32_setup.probe({*fw["pins"], *(d["pin"] for d in leds.values())}, chip, periph)},
            "rcc": rcc_address(chip.facts["series"]) if chip else 0, "enables": [*stm32_setup.watch(chip), *(rcc_address(series) + o for o in stm32_clocks.WRITTEN.get(series, ()))], "hse": hse, "chip": chip, "fw": fw, "periph": periph, "part": part, "leds": leds}


def _after_run(look: dict, end: dict, elf: str) -> tuple[list, list, list, set]:
    """(errors, pins set up otherwise than the pin file says, what isn't checked, which of SysTick and the timers count) from the chip as it ended."""
    regs, chip, periph = end["registers"], look["chip"], look["periph"]
    counting = {n.removesuffix(".CR1") for n, v in regs.items() if (n == "SysTick" or n.startswith("timer")) and v & 1}
    errors, other, unchecked = [], [], []
    if (n := end["exception"]) == 3 and renode_cpu(look["part"]).startswith(NO_FAULT_REGISTERS):
        errors.append("the firmware ended in a HardFault (a null pointer called, an address that isn't there, an undefined instruction): "
                      "renode(open=...) with run and stack shows where")
    elif n >= 16 and any(x.name.split("@")[0] == "Default_Handler" and x.address <= end["pc"] < x.address + max(x.size, 8) for x in read_elf(elf).symbols.values()):
        errors.append(f"the firmware ended in Default_Handler, an endless loop: interrupt {n - 16} is on and has no handler of its own")
    if chip is None:
        return errors, other, [f"whether the firmware sets up clocks, pins and baud rates as the chip needs is not checked: no data for {look['part']} here"], counting
    wrote, switched_on = end["rcc"], {}         # [offset, value] of the program's writes to the RCC, in order; and every bit it ever wrote 1
    for at, v in wrote:
        switched_on[at] = switched_on.get(at, 0) | v
    apb = stm32_clocks.apb_clocks(look["fw"], look["part"])
    of = {n: apb[1 if d["addr"] < stm32_clocks.APB2_FROM else 2] for n, d in periph.items()} if apb else None
    e, other = stm32_setup.judge(look["fw"]["pins"], chip, regs, switched_on, {n for n, d in periph.items() if d["type"] == "UART.STM32_UART"}, of)
    if chip.facts["series"] == "stm32f1":
        unchecked += [f"{ref} on {d['pin']}: a peripheral drives the pin, and Renode's STM32F1 ports pass nothing of that on, so the LED shows nothing. For a "
                      f"timer's channel give the pin's function in the pin file ({d['pin']}: TIM3_CH1, say)"
                      for ref, d in sorted(look["leds"].items()) if "timer" not in d and stm32_setup.mode("stm32f1", regs, d["pin"])[0] == "af"]
    series = chip.facts["series"]
    clock = stm32_clocks.core_clocks(series, {r: regs[f"RCC.{r}"] for r in stm32_clocks.SETTINGS[series][0]}, wrote, look["hse"]) if series in stm32_clocks.SETTINGS else None
    wrong, unknown = stm32_clocks.disagrees(look["fw"], look["part"], clock)
    return errors + e + [wrong] * bool(wrong), other, unchecked + [unknown] * bool(unknown), counting


def _is_real(at: int, part: str) -> bool | None:
    """Whether the chip has something at this address; None for a chip REAL_BLOCKS doesn't know."""
    if cpu := chip_platforms.cpu_for(part):
        return chip_platforms.is_real(cpu, at) or any(lo <= at < hi for lo, hi in ALWAYS_REAL)
    text = next((t for p, t in REAL_BLOCKS if re.match(p, part, re.I)), None)
    if text is None:
        return None
    if any(lo <= at < hi for lo, hi in ALWAYS_REAL):
        return True
    return any(int(a, 16) <= at // NOTHING_BLOCK <= int(z or a, 16)
                               for a, _, z in (r.partition("-") for r in text.split()))


def _some(lines, where) -> list[str]:
    """The first MAX_ERRORS of them, and a line that says how many more there are."""
    lines = list(lines)
    return lines[:MAX_ERRORS] + ([f"and {len(lines) - MAX_ERRORS} more: see {where}"] if len(lines) > MAX_ERRORS else [])


def nothing_at(line: str) -> tuple[int | None, str | None, int] | None:
    """(the code's address, the peripheral's name, the address) of a warning about an access to what Renode hasn't got, else None.
    The first two are None where Renode doesn't say them."""
    m = NOTHING_THERE.search(line)
    return m and (int(m["pc"], 16) if m["pc"] else None, (m["tag"] or m["name"] or "").strip("_").replace("_", " ") or None, int(m["at"] or m["svd"], 16))


def _nothing_there(log: Path, part: str) -> tuple[list[str], list[str]]:
    """(errors, not modelled) from a run's accesses to what the simulated chip hasn't got: an error where the real chip has
    nothing either. One line per peripheral that Renode can name, else per block of NOTHING_BLOCK bytes, in the order first met."""
    blocks: dict[int | str, dict] = {}
    with open(log, encoding="utf-8", errors="replace") as fh:      # line by line: the log can be long
        for ln in fh:
            if "[WARNING] sysbus: " in ln and (m := NOTHING_THERE.search(ln)):
                _, name, at = nothing_at(ln)
                b = blocks.setdefault(name or at // NOTHING_BLOCK, {"at": set(), "how": set(), "reg": {}, "pc": m["pc"]})
                b["at"].add(at)
                b["how"].add(m["how"].lower())
                if m["reg"]:
                    b["reg"][m["reg"]] = None
    errors, unmodelled = [], []
    for n, b in blocks.items():
        lo, hi = min(b["at"]), max(b["at"])
        where = ", ".join(b["reg"]) or f"0x{lo:08X}" + (f" to 0x{hi:08X}" if hi != lo else "")
        what = f"{' and '.join(sorted(b['how']))} at {where}" + (f", first from code at {b['pc']}" if b["pc"] else "")
        if lo // NOTHING_BLOCK * NOTHING_BLOCK in DEBUG_UNIT:
            continue
        if isinstance(n, str):
            unmodelled.append(f"{n}: Renode has no model of it; {what}: writes were lost, and reads gave "
                              f"{'the value after reset' if b['reg'] else '0'}")
        elif b["at"] == {4} and b["how"] == {"read"} and re.match(r"STM32F0", part, re.I):
            unmodelled.append(f"{what}: ST's start-up code for some F0 looks there which memory the chip started from; Renode has "
                              "no second address for the flash there and gives 0, which it takes for a normal start")
        elif (real := _is_real(lo, part)) is None:
            unmodelled.append(f"{what}: not checked whether that is an error, as the addresses a {part} has are not known here")
        elif real:
            unmodelled.append(f"{what}: Renode has nothing there, so writes were lost and reads gave 0")
        else:
            errors.append(f"{what}: " + (f"nothing the {part}'s firmware should use (a null pointer?)" if lo < NOTHING_BLOCK else
                                        f"the {part} has nothing there (a wrong address, or firmware for another chip)"))
    return tuple(found[:MAX_ERRORS] + ([f"and {len(found) - MAX_ERRORS} more such places: see {log}"] if len(found) > MAX_ERRORS else [])
                 for found in (errors, unmodelled))


_CHIP_NAMES = re.compile(r"STM32(?:[A-Z]\d[0-9X][0-9A-Z]|[A-Z]\d[A-Z]\d|[A-Z]{2}\d{2}|[A-Z]\d?)|NRF54[A-Z]\d{2}|NRF\d{4,5}|RP2\d{3}|ESP32(?:-?[A-Z]\d)?|ATSAM[A-Z]\d+|"
                         r"(?:LPC|GD32|CH32|MAX32)[A-Z]?\d+")
_AVR_NAMES = re.compile(r"(?:AT)?(MEGA|TINY)(\d+(?:U\d|HV[AB]|RF[AR]\d|[MC]1|PB)?)[A-Z]*((?:/\d+)*)")


def _chip_lines(name) -> set[str]:
    """Which chips a text names, without package, memory size or order code: STM32F407, NRF52840, ATMEGA328. Several
    for 'ATtiny25/45/85'. Empty when it names none this knows ('MCU', 'cortexm4', '')."""
    t = re.sub(r"^([MT])(?=\d+[A-Z]*$)", lambda m: {"M": "MEGA", "T": "TINY"}[m[1]], str(name or "").strip().upper())    # avrdude's m328p
    t = re.sub(r"(MEGA|TINY|NRF|STM32)\s+(?=[A-Z]?\d)", r"\1", t)     # 'ATmega 32U4', but not the clock in 'ATmega328 16MHz'
    return {*_CHIP_NAMES.findall(t), *(f"AT{m[1]}{n}" for m in _AVR_NAMES.finditer(t) for n in (m[2], *m[3].split("/")[1:]))}


def _same_line(a: str, b: str) -> bool:
    """STM32 names may be cut short or have an x for any character ('STM32F4', 'STM32F40x'); others are equal or not."""
    return a == b or a.startswith("STM32") and b.startswith("STM32") and all(x == y or "X" in (x, y) for x, y in zip(a, b))


def _refuse_other_chip(S: _Sch, firmware: str | None) -> list[str]:
    """Raise when the firmware's pin file names another chip than the board's. Only the chip's line counts: another
    package or memory size is check_firmware_pins' to report. Returns what to say when it could not be compared."""
    named = read_firmware(firmware).get("mcu") if firmware else None
    fw, board = _chip_lines(named), set().union(*map(_chip_lines, S.part_names))
    if not named or any(_same_line(a, b) for a in fw for b in board):
        return []
    if fw == {"ATMEGA328"} and board == {"ATMEGA328PB"}:
        return [f"the pin file is for {named}, the board has {S.part_names[0]}: such firmware usually runs on the PB, whose extra "
                "port and timers it doesn't know"]
    if not fw or not board or re.search(r"\d\w*[/,]\s*\w*\d", str(named)):      # no name known here, or a list only partly read
        return [f"the pin file's chip {named!r} was not compared with the board's {S.part_names[0]}: name not recognised"]
    raise ValueError(f"the firmware's pin file {firmware} is for {named}, but {S.mcu} on the board is {S.part_names[0]}: not run. "
                     f"Build the firmware for {S.part_names[0]}, or correct the chip in the pin file")


def _elf_for_another(S: _Sch, elf: str) -> list[str]:
    """What the program itself says against the board's STM32: ST's start-up file or header for another chip, which its debug information names
    (a program without any says nothing), and a stack above the chip's RAM."""
    part = next(n for n in S.part_names if renode_cpu(n))
    data, chip = Path(elf).read_bytes(), chip_of([part])
    if not part.upper().startswith("STM32"):
        return []
    names = re.findall(rb"startup_(stm32[a-z]\d{3}\w{2})\.[sS]\b", data) or re.findall(rb"\b(stm32[a-z]\d{3}\w{2})\.h\b", data)
    built = {n.decode()[:9].upper() for n in names}
    out = []
    if built and part[:9].upper() not in built:
        out.append(f"the program was compiled for an {' or '.join(sorted(built))}, by the start-up file or header it names, and {S.mcu} on the board is {part}: "
                   f"build it for that one")
    if chip and data[:5] == b"\x7fELF\x01":
        at, phoff = int(chip.facts["ram_at"], 16), int.from_bytes(data[28:32], "little")
        heads = [struct.unpack_from("<5I", data, phoff + i * 32) for i in range(int.from_bytes(data[44:46], "little"))]
        first = min(((addr, off) for kind, off, _, addr, size in heads if kind == 1 and size >= 8), default=None)
        stack = int.from_bytes(data[first[1]:first[1] + 4], "little") if first else 0       # the vector table's first word
        if at + chip.ram < stack <= at + (1 << 20):
            out.append(f"the program's stack starts at 0x{stack:08X}, and {part} has {chip.ram // 1024} KB of RAM, up to 0x{at + chip.ram:08X}: it is linked for a larger chip")
    return out


def _uart_text(b: bytes) -> str:
    return b.decode("utf-8", errors="replace").replace("\r", "")


def _clear_results(out: Path) -> None:
    """Remove what an earlier run wrote to `out`, and nothing else: the folder may be the user's own."""
    for f in [*out.glob("uart_*.txt"), *(out / n for n in ("leds.txt", "outputs.txt", "events.txt", "ran.txt", "usb.json", "fault.txt"))]:
        f.unlink(missing_ok=True)


@mcp.tool()
def run_firmware(schematic: str | None = None, elf: str | None = None, firmware: str | None = None, seconds: float = RUN_SECONDS,
                 out_dir: str | None = None, mcu: str | None = None, inputs: list | None = None,
                 register_tables: str | list[str] | None = None, chips: str | list[str] | None = None,
                 build: BuildOptions | None = None, peer: str | dict | None = None) -> dict:
    """Compile a firmware folder, check its pins and run it on the simulated board, in one call. elf: that folder, or a finished ELF.
    The folder is create(firmware=...)'s, or your own with a CMakeLists.txt, Makefile, platformio.ini or .ino at its top. It adds
    `build`: {ok, kind, elf, flash and ram: {used, of, percent}, errors and warnings by file and line, log}, and `pins`, as
    check_firmware_pins, when it has a pin file. A failed compile ends there. Building runs the project's own scripts on this
    computer, so only the folder you name is built. build: {"files": {"src/main.c": "whole new text"} written before compiling (program
    sources only), "target", "args", "command": [...] for any other build system, "compiler", "only": true to compile without running (a schematic then adds the pin check), "timeout_s": 300}.
    The run is a Renode simulation of this board (as export_renode: the MCU's CPU
    file, LEDs and buttons, inputs held at their pull, the bus parts Renode models at their strap
    addresses, and the parts with a register table as generated models) for `seconds` of virtual
    time. Returns {uart: {name: text}, leds: [{led, t, on}], outputs: [{pin, net, t, level}] (each change of
    the other output pins, low at first; an open-drain pin's 1 is released; the first 1000, all in dir's
    outputs.txt; STM32 and nRF only), inputs: [{at, ...the input, uart:
    {name: text printed from it to the next}}], held, errors, not_modelled, ran_seconds, dir}.
    errors includes a fault the firmware ended in, reads and writes at addresses where the chip has nothing (told by its family, so not what only
    another chip of the family has, nor RAM or flash beyond this one's size) and, on an STM32, what works in Renode only: a clock
    never turned on, a bus pin set up wrong, a stray interrupt at the end, a program built for another STM32; set_up_otherwise, pins that ended unlike the pin
    file; not_modelled, accesses to a real peripheral that Renode leaves out.
    Renode: the RENODE environment variable (executable or folder) or PATH. firmware: its pin file,
    which settles which bus a part is on and the pulls, and names the chip: another than the board's is refused.
    inputs: what happens to the board at a virtual time `at` (seconds), checked before the run:
    {"at": 0.5, "press": "SW5"}, {"at": 0.7, "release": "SW5"} (a button export_renode found);
    {"at": 0.8, "adc": "PA0", "volts": 1.65} (0..3.3 V on the pin's ADC channel; STM32F0, nRF52840 and nRF52833);
    {"at": 1, "pin": "PA7", "level": 1}; {"at": 1.2, "read": 0x40000434} (a 32-bit word of the
    bus, returned as the applied input's value: a register the firmware set); {"at": 0.3, "uart":
    "usart1", "text": "ping\r"} typed into one of the board's UARTs (export_renode's uarts and
    uart_connectors), "hex": "0F A3 00" in place of text for bytes that are none; {"at": 0.1, "part": "U3", "set": {"Temperature": 23.5}} for a property of a
    bus part Renode models (the BME280's Temperature in C, Pressure in kPa, Humidity in %, ...); {"at": 0.5, "usb":
    "80"}: a HID output report from the USB host, as hex bytes (the report ID first, if the device uses IDs); {"at": 2, "cable": false}: pulls the
    USB cable out, true plugs it in (nRF52840, nRF52833; it is in from the start unless there is a peer).
    STM32F042 / F072 with USB in use: a simulated host enumerates the board and polls it, and the
    result has usb: {configured, device, interfaces, strings, reports: [{t, ep, data, fields}] (the last 2000
    changes; reports_total counts all), out, notifications, errors (also in the result's errors), not_simulated (also in not_modelled)}; a CDC device's serial data is the UART "usbHost", to read and to type into.
    peer: a second device on the same air, for an MCU with a simulated radio (nRF52840, nRF52833, nRF54L15). "ble_hid_host": a computer that
    connects to a Bluetooth gamepad, keyboard or mouse, pairs and takes its reports; the result has peer: {device, connected, encrypted, paired,
    interval_ms, battery, reports: [{t, id, data, fields}] (changes only; reports_total counts all), sent, log, errors (also in the result's errors),
    not_simulated}. Or {"elf": ..., "chip": "nRF52840"}: any other program; peer: {uart, errors}. inputs for it: {"at": 2, "peer": "out 2 50ff"}
    (ble_hid_host: out <report id> <hex>, disconnect, forget, off, on), {"at": 3, "air": 20}: from then on 20 of 100 packets get lost.
    Chips and what is modelled: see export_renode. out_dir: default <project>/renode.
    register_tables: the user's own register tables, as export_renode. chips: the user's own chips, as there."""
    if not 0 < seconds <= MAX_RUN_SECONDS:
        raise ValueError(f"seconds must be in (0, {MAX_RUN_SECONDS}]")
    if not elf:
        raise ValueError("elf: the firmware's folder, or its ELF file")
    if build is not None and not Path(elf).is_dir():
        raise ValueError(f"build is for a project's folder, and {elf} is {'a file' if Path(elf).exists() else 'not there'}")
    if Path(elf).is_dir():
        from .fw_run import run_project
        return run_project(schematic, elf, firmware, build, mcu, seconds=seconds, out_dir=out_dir, inputs=inputs, register_tables=register_tables, chips=chips, peer=peer)
    if not schematic:
        raise ValueError("schematic: the board to run it on")
    if not Path(elf).is_file():
        raise FileNotFoundError(f"No firmware ELF at {elf}")
    out = Path(out_dir) if out_dir else Path(schematic).parent / "renode"
    S = _Sch(schematic, mcu, fitted=True)
    not_compared = _refuse_other_chip(S, firmware)
    beside = Peer(peer) if peer is not None else None
    if beside and not chip_platforms.index().get(next(filter(None, map(renode_cpu, S.part_names)), None), {}).get("radio"):
        raise ValueError(f"peer: {S.part_names[0]} has no simulated radio")
    if any(chip_for(n) for n in S.part_names):
        from .bench_worker import run_board
        if chips:
            raise ValueError(f"chips of your own can't be simulated beside {S.part_names[0]} yet: only with the microcontrollers "
                             f"Renode runs ({RENODE_FAMILIES})")
        res = run_board(schematic, elf, firmware, seconds, str(out), mcu, inputs, register_tables)
        return {**res, "not_modelled": [*res.get("not_modelled", []), *not_compared]}
    ex = _export(S, schematic, str(out), firmware, str(Path(elf).resolve().as_posix()), register_tables, chips)
    ex["machine"] = Path(schematic).stem
    timed = _event_lines(inputs or [], S, ex, seconds, beside)
    exe = renode_exe()
    _clear_results(out)
    d = out.resolve().as_posix()
    leds = [(ref, f"sysbus.{v['port']}.{_ident(ref)}") for ref, v in sorted(ex["leds"].items())]
    resc = [watch_owner(), *[f"include {_mon_path(c)}" for c in ex["includes"]],
            *([*beside.load(out, _mon_path, RESET_VECTORS), *chip_platforms.together([ex["cpu"], beside.cpu])] if beside else []), f"mach create {json.dumps(ex['machine'])}",
            f"machine LoadPlatformDescription {_mon_path(ex['repl'])}",
            f"sysbus LoadELF {_mon_path(elf)}", RESET_VECTORS, *chip_platforms.ready(ex["cpu"], bool(ex["usb"]) and not beside), *([beside.connect(ex["cpu"])] if beside else []), f"logLevel {RENODE_LOG_LEVEL}", "logLevel 2 sysbus",   # its warnings: see NOTHING_THERE
            _TAP % {"dir": d, "leds": leds, "outputs": [(p, *_renode_port(p)) for p in ex["outputs"]]}, *map(_lasting, _hold_lines(ex["held"])), "emulation SetGlobalAdvanceImmediately true"]
    look = _looked_at(ex["cpu"], next(n for n in S.part_names if renode_cpu(n)), firmware, ex["leds"], S)
    if look:
        resc.append(_RCC_TAP % {"rcc": look["rcc"], "registers": look["enables"]})
    chip_paths = {d["path"]: d["ref"] for d in ex["attached"] if "chip" in d}
    resc += [f"logLevel 2 {path}" for path in chip_paths]       # what a chip of the user's own has to say (silicon/)
    now = 0.0
    for i, (t, cmds, _) in enumerate(timed):
        if t > now:
            resc.append(f'emulation RunFor "{t - now:.6f}"')
            now = t
        resc += [*map(_lasting, cmds), f'python "_mark({i})"']
    if seconds > now:
        resc.append(f'emulation RunFor "{seconds - now:.6f}"')
    (out / "chip.json").unlink(missing_ok=True)
    if look:
        resc.append(_CHIP_DONE % {"path": d + "/chip.json", "registers": sorted(look["registers"].items())})
    if ex["usb"]:
        resc.append(_USB_DONE % {"path": d + "/usb.json", "host": f"sysbus.{ex['usb']}"})
    resc += [_DONE % {"dir": d, "faults": [] if ex["cpu"].startswith(NO_FAULT_REGISTERS) else list(FAULT_REGISTERS)}, "quit"]
    run = out / "run.resc"
    run.write_text("\n".join(resc) + "\n", encoding="utf-8")
    log = out / "renode.log"
    limit = RENODE_START_S + WALL_PER_VIRTUAL * seconds
    errors = _elf_for_another(S, elf)
    # not in `out`: Renode cuts the history's path at a ; or a quote, which a user's folder may have
    with open(log, "wb") as fh, tempfile.TemporaryDirectory(prefix="boardman-renode-", ignore_cleanup_errors=True) as home:
        try:
            subprocess.run([str(exe), *renode_args(Path(home)), "-e", f"include {_mon_path(run)}"], cwd=exe.parent, stdin=subprocess.DEVNULL,
                           stdout=fh, stderr=subprocess.STDOUT, timeout=limit, check=False)
        except subprocess.TimeoutExpired:
            errors.append(f"Renode still running after {limit:g} s wall time: killed")
    text = log.read_text(encoding="utf-8", errors="replace")
    if beside:                                  # with two machines each line says whose it is: the board's goes on without that, the other's in a file of its own
        lines = text.splitlines(keepends=True)
        log = out / "board.log"
        (out / "peer.log").write_text("".join(ln for ln in lines if f"] {peers.MACHINE}/" in ln), encoding="utf-8")
        text = "".join(ln.replace(f"] {ex['machine']}/", "] ", 1) for ln in lines if f"] {peers.MACHINE}/" not in ln)
        log.write_text(text, encoding="utf-8")
    said = [ln.strip() for ln in text.splitlines()]     # "There was an error executing command '...':", why on the next line
    errors += _some(dict.fromkeys(" ".join([ln, *said[i + 1:i + 2]] if ln.endswith(":") else [ln])
                                  for i, ln in enumerate(said) if RENODE_ERROR.search(ln)), str(log))
    if (out / "fault.txt").is_file() and (why := fault(*map(int, (out / "fault.txt").read_text().split()))):
        errors.append(f"the firmware ended in a fault: {'; '.join(why['why'])}" + (f" at {why['address']}" if "address" in why else "")
                      + f" (CFSR {why['CFSR']}): renode(open=...) with run and stack shows where")
    raw = {f.stem[len("uart_"):]: f.read_bytes() for f in sorted(out.glob("uart_*.txt"))}
    uart = {k: _uart_text(b) for k, b in raw.items() if b}
    transitions = []
    if (out / "leds.txt").is_file():
        for ln in (out / "leds.txt").read_text(encoding="utf-8").splitlines():
            t, ref, on = ln.split()
            transitions.append({"led": ref, "t": float(t), "on": on == "1"})
    changes = []
    if (out / "outputs.txt").is_file():
        for ln in (out / "outputs.txt").read_text(encoding="utf-8").splitlines():
            t, pin, level = ln.split()
            changes.append({"pin": pin, "net": S.gpio[pin][1], "t": float(t), "level": int(level)})
    marks = []                                   # (event index, virtual time, {uart: bytes so far})
    if (out / "events.txt").is_file():
        for ln in (out / "events.txt").read_text(encoding="utf-8").splitlines():
            i, t, *counts = ln.split()
            kv = [c.split("=") for c in counts]
            marks.append((int(i), float(t), {k: int(v) for k, v in kv if k != "@"}, [int(v) for k, v in kv if k == "@"]))
    applied = []
    for j, (i, t, at, got) in enumerate(marks):
        upto = marks[j + 1][2] if j + 1 < len(marks) else {k: len(b) for k, b in raw.items()}
        ev = dict(timed[i][2])
        if "uart" in ev:   # a typed input: its UART goes under "into", "uart" holds what was printed
            ev["into"] = ev.pop("uart")
        applied.append({**ev, "at": t, **({"value": got[0]} if got else {}),
                        "uart": {k: _uart_text(b[at.get(k, 0):upto.get(k, len(b))]) for k, b in raw.items() if b}})
    if len(applied) < len(timed):
        errors.append(f"only {len(applied)} of {len(timed)} inputs were applied: see {log}")
    ran = out / "ran.txt"
    if not ran.is_file():
        errors.append(f"Renode stopped before the run ended: see {log}")
    nowhere, unmodelled = _nothing_there(log, next(n for n in S.part_names if renode_cpu(n)))
    errors += nowhere
    set_up, unchecked, counting = [], [], set()
    if (out / "chip.json").is_file():
        wrong, set_up, unchecked, counting = _after_run(look, json.loads((out / "chip.json").read_text(encoding="utf-8")), elf)
        errors += wrong
    clock = [n for n in ex["clock"] if counting - ({"SysTick"} if n.startswith("timers:") else set())]
    host, not_modelled = {}, [*ex["not_modelled"], *clock, *unchecked, *not_compared, *unmodelled]
    not_modelled += [f"{ref}: {why}" for path, ref in chip_paths.items()
                     for why in dict.fromkeys(re.findall(rf"\[WARNING\] {re.escape(path.removeprefix('sysbus.'))}: (.+)", text))]
    if ex["usb"] and (out / "usb.json").is_file():
        host = {"usb": usb_overlay.summary(json.loads((out / "usb.json").read_text(encoding="utf-8")))}
        not_modelled += [f"USB: {w}" for w in host["usb"]["not_simulated"]]
        errors += _some(dict.fromkeys("USB: " + e["why"] for e in host["usb"]["errors"]), str(out / "usb.json"))
    if beside:
        host["peer"] = beside.result(out)
        errors += _some(("peer: " + e for e in host["peer"]["errors"]), str(out / f"peer_{beside.console}.txt"))
    return {"uart": uart, **host, "leds": transitions, "outputs": first(changes, MAX_CHANGES), "inputs": applied, "held": ex["held"], "errors": errors,
            **({"set_up_otherwise": set_up} if set_up else {}), "not_modelled": not_modelled, "ran_seconds": float(ran.read_text()) if ran.is_file() else 0.0,
            "dir": str(out)}
