"""Firmware and board agree: every pin the firmware sets up is on the chip, wired, wired to what
the firmware thinks it is, and in the role the far end expects; and the Renode board generated
from the schematic drives each LED and button at the right pin and polarity.

A board and its firmware are written apart (CubeMX or a devicetree on one side, KiCad on the
other), so the classic bring-up bugs are disagreements between them: two pins swapped, SCL and
SDA crossed, TX wired to TX, the wrong chip variant picked, an output pushed against another
part's output, a button input left floating. Each test here puts one such mistake in and expects
a failure naming the pin; the clean design must pass with nothing to say.

Firmware pin choices come in many formats; each reader turns one into the same pin map
({pin: {function, label, pull}}), so the checks and the simulator export are chip-agnostic.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import unittest
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project

ALLOWED = (ValueError, KeyError, FileNotFoundError, TypeError)
_n = [0]


def _F():
    from kicad_mcp import firmware  # late: written alongside this test
    return firmware


# ---------------------------------------------------------------------------- the board
def _mcu(work, pull_up=True, uart_chip=False, uart_cross=True):
    """STM32F401CCU (QFN48): PA5 -> R1 -> D1 -> GND (LED_A, active high); PA6 -> D2 K, D2 A -> R2
    -> +3V3 (LED_B, active low); PC13 = BTN, SW1 to GND, R3 pull-up; PB6/PB7 = SCL/SDA to U2
    LM75B with pull-ups; PB8 = ALERT from U2's open-collector O.S.; PA2/PA3 = UART_TX/UART_RX to
    J1 (or to a CH340G's RXD/TXD, crossed or not)."""
    _n[0] += 1
    sch = create_project(str(work / f"fw{_n[0]}"), "fw")["schematic"]
    A = SC.add_symbol
    A(sch, "MCU_ST_STM32F4:STM32F401CCUx", 100, 100, ref="U1", value="STM32F401CCUx",
      footprint="Package_DFN_QFN:QFN-48-1EP_7x7mm_P0.5mm_EP5.6x5.6mm")
    for p in ("1", "9", "24", "36", "48"):
        SC.connect_power(sch, f"U1.{p}", "+3V3")
    for p in ("8", "23", "35", "47", "49"):
        SC.connect_power(sch, f"U1.{p}", "GND")
    SC.label_pin(sch, "U1.15", "LED_A")
    A(sch, "Device:R", 160, 60, ref="R1", value="1k", footprint="Resistor_SMD:R_0603_1608Metric")
    SC.label_pin(sch, "R1.1", "LED_A")
    SC.label_pin(sch, "R1.2", "LED_A_R")
    A(sch, "Device:LED", 180, 60, ref="D1", value="LED", footprint="LED_SMD:LED_0603_1608Metric")
    SC.label_pin(sch, "D1.2", "LED_A_R")      # A
    SC.connect_power(sch, "D1.1", "GND")      # K
    SC.label_pin(sch, "U1.16", "LED_B")
    A(sch, "Device:LED", 160, 80, ref="D2", value="LED", footprint="LED_SMD:LED_0603_1608Metric")
    SC.label_pin(sch, "D2.1", "LED_B")        # K on the pin
    SC.label_pin(sch, "D2.2", "LED_B_R")
    A(sch, "Device:R", 180, 80, ref="R2", value="1k", footprint="Resistor_SMD:R_0603_1608Metric")
    SC.label_pin(sch, "R2.1", "LED_B_R")
    SC.connect_power(sch, "R2.2", "+3V3")
    SC.label_pin(sch, "U1.2", "BTN")
    A(sch, "Switch:SW_Push", 40, 60, ref="SW1", value="SW_Push", footprint="Button_Switch_SMD:SW_SPST_PTS645")
    SC.label_pin(sch, "SW1.1", "BTN")
    SC.connect_power(sch, "SW1.2", "GND")
    if pull_up:
        A(sch, "Device:R", 40, 80, ref="R3", value="10k", footprint="Resistor_SMD:R_0603_1608Metric")
        SC.label_pin(sch, "R3.1", "BTN")
        SC.connect_power(sch, "R3.2", "+3V3")
    A(sch, "Sensor_Temperature:LM75B", 160, 130, ref="U2", value="LM75B", footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    SC.connect_power(sch, "U2.8", "+3V3")
    for p in ("4", "5", "6", "7"):
        SC.connect_power(sch, f"U2.{p}", "GND")
    for pin, net in (("U1.42", "SCL"), ("U1.43", "SDA"), ("U2.2", "SCL"), ("U2.1", "SDA"),
                     ("U1.45", "ALERT"), ("U2.3", "ALERT")):
        SC.label_pin(sch, pin, net)
    for i, net in enumerate(("SCL", "SDA", "ALERT")):
        A(sch, "Device:R", 200 + 15 * i, 110, ref=f"R{4 + i}", value="4k7", footprint="Resistor_SMD:R_0603_1608Metric")
        SC.label_pin(sch, f"R{4 + i}.1", net)
        SC.connect_power(sch, f"R{4 + i}.2", "+3V3")
    SC.label_pin(sch, "U1.12", "UART_TX")
    SC.label_pin(sch, "U1.13", "UART_RX")
    if uart_chip:
        A(sch, "Interface_USB:CH340G", 40, 150, ref="U3", value="CH340G", footprint="Package_SO:SOIC-16_3.9x9.9mm_P1.27mm")
        SC.connect_power(sch, "U3.16", "+3V3")
        SC.connect_power(sch, "U3.1", "GND")
        rxd, txd = ("U3.3", "U3.2") if uart_cross else ("U3.2", "U3.3")
        SC.label_pin(sch, rxd, "UART_TX")     # crossed: the MCU's TX into the bridge's RXD
        SC.label_pin(sch, txd, "UART_RX")
    else:
        A(sch, "Connector_Generic:Conn_01x03", 40, 150, ref="J1", value="UART", footprint="Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical")
        SC.connect_power(sch, "J1.1", "GND")
        SC.label_pin(sch, "J1.2", "UART_TX")
        SC.label_pin(sch, "J1.3", "UART_RX")
    return sch


GOOD = {"mcu": "STM32F401CCUx", "pins": {
    "PA5": {"function": "GPIO_Output", "label": "LED_A"},
    "PA6": {"function": "GPIO_Output", "label": "LED_B"},
    "PC13": {"function": "GPIO_Input", "label": "BTN"},
    "PB6": {"function": "I2C1_SCL"}, "PB7": {"function": "I2C1_SDA"},
    "PB8": {"function": "GPIO_EXTI8", "label": "ALERT"},
    "PA2": {"function": "USART2_TX"}, "PA3": {"function": "USART2_RX"}}}


def _ioc(design):
    """The same design as a CubeMX .ioc (keys as CubeMX writes them, with pin suffixes)."""
    alias = {"PC13": "PC13-ANTI_TAMP", "PA0": "PA0-WKUP"}
    lines = ["#MicroXplorer Configuration settings - do not modify", "File.Version=6",
             f"Mcu.UserName={design['mcu']}", f"Mcu.PinsNb={len(design['pins'])}"]
    for i, (pin, d) in enumerate(design["pins"].items()):
        k = alias.get(pin, pin)
        lines.append(f"Mcu.Pin{i}={k}")
        lines.append(f"{k}.Signal={d['function']}")
        if d.get("label"):
            lines.append(f"{k}.GPIO_Label={d['label']}")
        if d.get("pull"):
            lines.append(f"{k}.GPIO_PuPd={ {'up': 'GPIO_PULLUP', 'down': 'GPIO_PULLDOWN'}[d['pull']] }")
            lines.append(f"{k}.GPIOParameters=GPIO_PuPd,GPIO_Label")
    return "\n".join(lines) + "\n"


def _dts(design):
    """The same design as a Zephyr board overlay."""
    gp = lambda pin: f"&gpio{pin[1].lower()} {int(pin[2:])}"  # noqa: E731
    out = [f"/* {design['mcu']} */", "/ {", "  leds {", '    compatible = "gpio-leds";']
    ins = []
    for pin, d in design["pins"].items():
        if d["function"] == "GPIO_Output":
            out.append(f"    {d['label'].lower()}: {d['label'].lower()} {{ gpios = <{gp(pin)} GPIO_ACTIVE_HIGH>; "
                       f"label = \"{d['label']}\"; }};")
        elif d["function"].startswith("GPIO_"):
            flag = {"up": "GPIO_PULL_UP", "down": "GPIO_PULL_DOWN"}.get(d.get("pull"), "0")
            ins.append(f"    {d['label'].lower()}: {d['label'].lower()} {{ gpios = <{gp(pin)} {flag}>; "
                       f"label = \"{d['label']}\"; }};")
    out += ["  };", "  buttons {", '    compatible = "gpio-keys";'] + ins + ["  };", "};"]
    per = {}
    for pin, d in design["pins"].items():
        m = re.match(r"(I2C\d|USART\d|SPI\d)_(\w+)", d["function"])
        if m:
            per.setdefault(m.group(1).lower(), []).append(f"&{m.group(1).lower()}_{m.group(2).lower()}_{pin.lower()}")
    for inst, refs in per.items():
        out += [f"&{inst} {{", f"  pinctrl-0 = <{' '.join(refs)}>;", '  status = "okay";', "};"]
    return "\n".join(out) + "\n"


def _write(work, design, fmt):
    _n[0] += 1
    d = work / f"firm{_n[0]}"
    d.mkdir()
    if fmt == "ioc":
        f = d / "fw.ioc"
        f.write_text(_ioc(design), encoding="utf-8")
    elif fmt == "dts":
        f = d / "board.overlay"
        f.write_text(_dts(design), encoding="utf-8")
    else:
        f = d / "pins.json"
        f.write_text(json.dumps(design), encoding="utf-8")
    return str(f)


def _bad(res, check=None, pin=None):
    return [f for f in res["findings"] if not f["ok"] and (check is None or f["check"] == check)
            and (pin is None or pin in (f.get("pin"), f.get("pins", [None])[0]) or pin in str(f.get("pins", "")))]


def _edit(design, **pins):
    d = json.loads(json.dumps(design))
    for k, v in pins.items():
        if v is None:
            d["pins"].pop(k, None)
        else:
            d["pins"][k] = v
    return d


# ---------------------------------------------------------------------------- readers
def test_every_firmware_format_reads_to_the_same_pin_map(work):
    """A CubeMX .ioc, a Zephyr overlay and a pins.json of one design read to the same pin map.
    Catches: CubeMX pin suffixes (PC13-ANTI_TAMP) kept in the pin name, a devicetree port letter
    or pin number misread, a peripheral role lost, a pull setting dropped."""
    F = _F()
    design = _edit(GOOD, PC13={"function": "GPIO_Input", "label": "BTN", "pull": "up"})
    maps = {fmt: F.read_firmware(_write(work, design, fmt)) for fmt in ("ioc", "dts", "json")}
    for fmt, m in maps.items():
        assert set(m["pins"]) == set(design["pins"]), (fmt, sorted(m["pins"]))
        assert m["pins"]["PC13"]["pull"] == "up", (fmt, m["pins"]["PC13"])
        assert m["pins"]["PB6"]["role"] == ("I2C1", "SCL"), (fmt, m["pins"]["PB6"])
        assert m["pins"]["PA2"]["role"] == ("USART2", "TX"), (fmt, m["pins"]["PA2"])
        assert m["pins"]["PA5"]["dir"] == "out" and m["pins"]["PC13"]["dir"] == "in", (fmt, m["pins"])
        assert m["pins"]["PA5"]["label"] == "LED_A", (fmt, m["pins"]["PA5"])
    assert maps["ioc"]["mcu"] == maps["json"]["mcu"] == "STM32F401CCUx"


DTS_ANY_PERIPHERAL = """
&tim2 { pinctrl-0 = <&tim2_ch1_pa0>; status = "okay"; };
&usbotg_fs { pinctrl-0 = <&usb_otg_fs_dm_pa11 &usb_otg_fs_dp_pa12>; status = "okay"; };
&spi1 { pinctrl-0 = <&spi1_sck_pa5 &spi1_miso_pa6 &spi1_mosi_pa7>; status = "okay"; };
&pinctrl {
  i2c0_default: i2c0_default {
    group1 { psels = <NRF_PSEL(TWIM_SCL, 0, 27)>, <NRF_PSEL(TWIM_SDA, 0, 26)>; };
  };
  uart1_default: uart1_default {
    group1 { psels = <NRF_PSEL(UART_TX, 1, 2)>; };
  };
};
"""
DTS_ANY_WANT = {"PA0": ("TIM2_CH1", None), "PA11": ("USB_OTG_FS_DM", None), "PA12": ("USB_OTG_FS_DP", None),
                "PA5": ("SPI1_SCK", ("SPI1", "SCK")), "PA6": ("SPI1_MISO", ("SPI1", "MISO")),
                "PA7": ("SPI1_MOSI", ("SPI1", "MOSI")), "P0.27": ("I2C0_SCL", ("I2C0", "SCL")),
                "P0.26": ("I2C0_SDA", ("I2C0", "SDA")), "P1.2": ("UART1_TX", ("UART1", "TX"))}


def test_devicetree_pinctrl_of_any_peripheral_is_read(work):
    """Every pinctrl pin is read, whatever the peripheral: STM32 labels with digits in the
    instance or signal (tim2_ch1_pa0) or several signal words (usb_otg_fs_dm_pa11), and nRF psels
    in a group named for its instance (i2c0_default -> group1). Catches: only letter-only
    instances like usart2 read, an instance cut at its first digit (i2c0 -> i2), the group node
    (group1) taken as the instance."""
    _n[0] += 1
    d = work / f"anyp{_n[0]}"
    d.mkdir()
    f = d / "board.overlay"
    f.write_text(DTS_ANY_PERIPHERAL, encoding="utf-8")
    pins = _F().read_firmware(str(f))["pins"]
    got = {p: (v["function"], v["role"]) for p, v in pins.items()}
    assert got == DTS_ANY_WANT, got
    assert all(v["dir"] == "periph" for v in pins.values()), pins


def test_pin_names_from_any_vendor_are_one_form(work):
    """Symbol and firmware pin names normalise to one form across vendors. Catches: 'AIN5/P0.29'
    not seen as P0.29, 'PA05' not as PA5, 'IO8' / 'GP8' not as GPIO8, a power pin read as a GPIO."""
    F = _F()
    cases = {"PA5": "PA5", "PA05": "PA5", "PC13-ANTI_TAMP": "PC13", "PB6 (I2C1_SCL)": "PB6",
             "AIN5/P0.29": "P0.29", "P0.18/~{RESET}": "P0.18", "P1_15": "P1.15", "GPIO8": "GPIO8",
             "IO8": "GPIO8", "GP8": "GPIO8", "VDD": None, "VSSA": None, "NRST": None, "PH1": "PH1",
             "XC2": None, "VREF+": None}
    for raw, want in cases.items():
        assert F.pin_name(raw) == want, (raw, F.pin_name(raw), want)


# ---------------------------------------------------------------------------- the check
def test_the_clean_design_passes_with_nothing_to_say(work):
    """Catches: a false alarm on a correct board (an LED through a resistor, an open-collector
    alert input, a UART to a header, power pins), whatever format the firmware is in."""
    sch = _mcu(work)
    for fmt in ("ioc", "dts", "json"):
        res = _F().check_firmware_pins(sch, _write(work, GOOD, fmt))
        assert res["passed"] and not res["warnings"], (fmt, _bad(res), res["warnings"])
        assert res["mcu"] == "U1"


MISTAKES = [
    # (name, design edit, check that must fail, pin it names)
    ("swapped_leds", {"PA5": {"function": "GPIO_Output", "label": "LED_B"},
                      "PA6": {"function": "GPIO_Output", "label": "LED_A"}}, "label", "PA5"),
    ("i2c_crossed", {"PB6": {"function": "I2C1_SDA"}, "PB7": {"function": "I2C1_SCL"}}, "role", "PB6"),
    ("no_such_pin", {"PD2": {"function": "GPIO_Output", "label": "X"}}, "pin", "PD2"),
    ("goes_nowhere", {"PA0": {"function": "GPIO_Output", "label": "Y"}}, "unwired", "PA0"),
    ("output_fights", {"PB8": {"function": "GPIO_Output", "label": "ALERT"}}, "contention", "PB8"),
]


def test_each_disagreement_fails_and_names_the_pin(work):
    """Catches: a mistake let through, or reported without saying which pin."""
    sch = _mcu(work)
    for name, edit, check_, pin in MISTAKES:      # every one, not a random draw
        res = _F().check_firmware_pins(sch, _write(work, _edit(GOOD, **edit), "json"))
        assert not res["passed"] and _bad(res, check_, pin), (name, res["findings"])


def test_a_different_chip_fails(work):
    """Firmware for an STM32F103 on an STM32F401 board fails; CubeMX's 'x' (any package or
    temperature code) matches a fitted part's real letter. Catches: the chip never compared, the
    'x' wildcard taken literally, a family match taken as the same chip."""
    sch = _mcu(work)
    for mcu, ok in (("STM32F103C8Tx", False), ("STM32F401CEUx", False), ("STM32F401CCU6", True),
                    ("STM32F401CCUx", True)):
        res = _F().check_firmware_pins(sch, _write(work, dict(GOOD, mcu=mcu), "json"))
        assert (not _bad(res, "mcu")) == ok, (mcu, res["findings"])


def test_a_pin_file_with_no_pins_is_not_a_pass(work):
    """Nothing in the file to compare: passed is None and says why, in each format; a chip that is
    named and wrong still fails. Catches: an empty pin map read as 'every pin matches'."""
    sch = _mcu(work)
    for fmt in ("ioc", "dts", "json"):
        res = _F().check_firmware_pins(sch, _write(work, dict(GOOD, pins={}), fmt))
        assert res["passed"] is None and res["status"] == "not checked" and "no pins" in res["why"], (fmt, res)
    res = _F().check_firmware_pins(sch, _write(work, {"mcu": "STM32F103C8Tx", "pins": {}}, "json"))
    assert res["passed"] is False and _bad(res, "mcu"), res


def test_uart_lines_must_cross(work):
    """The MCU's TX goes to the bridge's RXD. Wired TX to TXD fails on both lines; a header (pins
    with no role) says nothing. Catches: UART roles compared like I2C's (same name = right)."""
    res = _F().check_firmware_pins(_mcu(work, uart_chip=True), _write(work, GOOD, "json"))
    assert res["passed"], res["findings"]
    res = _F().check_firmware_pins(_mcu(work, uart_chip=True, uart_cross=False), _write(work, GOOD, "json"))
    assert _bad(res, "role", "PA2") and _bad(res, "role", "PA3"), res["findings"]


def test_a_button_input_needs_a_pull(work):
    """A button to ground with no pull-up on the board floats unless the firmware pulls it up.
    Catches: the floating input missed, the firmware's internal pull-up not counted."""
    sch = _mcu(work, pull_up=False)
    res = _F().check_firmware_pins(sch, _write(work, GOOD, "json"))
    assert any(w["check"] == "floating" and w["pin"] == "PC13" for w in res["warnings"]), res["warnings"]
    pulled = _edit(GOOD, PC13={"function": "GPIO_Input", "label": "BTN", "pull": "up"})
    res = _F().check_firmware_pins(sch, _write(work, pulled, "ioc"))
    assert not any(w["check"] == "floating" for w in res["warnings"]), res["warnings"]


def test_a_wired_pin_the_firmware_never_sets_up_warns(work):
    """UART_RX is wired but the firmware never configures PA3: the board's line goes nowhere in
    software. Catches: pins checked only from the firmware's side."""
    res = _F().check_firmware_pins(_mcu(work), _write(work, _edit(GOOD, PA3=None), "json"))
    assert any(w["check"] == "unused" and w["pin"] == "PA3" for w in res["warnings"]), res["warnings"]


def test_bad_firmware_input_is_refused(work):
    sch = _mcu(work)
    for bad in ({"pins": "x"}, {"mcu": "STM32F401CCUx", "pins": {"PA5": "GPIO_Output"}},
                {"mcu": "STM32F401CCUx", "pins": {"PA5": {"function": ""}}}):
        try:
            _F().check_firmware_pins(sch, _write(work, bad, "json"))
        except ALLOWED:
            continue
        raise AssertionError(f"accepted {bad}")
    for path in (str(work / "nope.ioc"), str(work)):
        try:
            _F().check_firmware_pins(sch, path)
        except ALLOWED:
            continue
        raise AssertionError(f"accepted {path}")


# ---------------------------------------------------------------------------- Renode
def _repl(text):
    """{name: (type, port)} and {port: {pin: name}} from a board .repl."""
    parts, wires, port = {}, {}, None
    for line in text.splitlines():
        m = re.match(r"^(\w+): ([\w.]+) @ (\w+)", line)
        if m:
            parts[m.group(1)] = (m.group(2), m.group(3))
            port = None
            continue
        m = re.match(r"^(\w+):\s*$", line)
        if m:
            port = m.group(1)
            continue
        m = re.match(r"^\s+(\d+) -> (\w+)@0", line)
        if m and port:
            wires.setdefault(port, {})[int(m.group(1))] = m.group(2)
        m = re.match(r"^\s+-> (\w+)@(\d+)", line)
        if m:
            last = list(parts)[-1]
            wires.setdefault(m.group(1), {})[int(m.group(2))] = last
    return parts, wires


def test_renode_board_wires_leds_and_buttons_as_drawn(work):
    """LED_A (PA5, active high) and LED_B (PA6, cathode on the pin: active low, inverted) and the
    button (PC13 to ground: pressing pulls low, inverted) land on the right ports and pins; the
    script loads the board, the firmware and a terminal on the UART the firmware uses.
    Catches: a wrong port letter or pin, LED or button polarity ignored, the CPU file for another
    chip, the UART window on a USART the firmware never set up."""
    out = work / "sim"
    res = _F().export_renode(_mcu(work), str(out), firmware=_write(work, GOOD, "ioc"), elf="build/fw.elf")
    repl = (out / "board.repl").read_text(encoding="utf-8")
    resc = (out / "board.resc").read_text(encoding="utf-8")
    assert 'using "platforms/cpus/stm32f4.repl"' in repl, repl
    parts, wires = _repl(repl)
    led = {n: t for n, t in parts.items() if t[0] == "Miscellaneous.LED"}
    btn = {n: t for n, t in parts.items() if t[0] == "Miscellaneous.Button"}
    assert wires["gpioPortA"][5] in led and wires["gpioPortA"][6] in led, (wires, repl)
    assert wires["gpioPortC"][13] in btn, (wires, repl)
    inv = {n: bool(re.search(rf"^{n}: .*\n(?:[ \t]+.*\n)*?[ \t]+invert: true", repl, re.M)) for n in list(led) + list(btn)}
    assert inv[wires["gpioPortA"][5]] is False and inv[wires["gpioPortA"][6]] is True, (inv, repl)
    assert inv[wires["gpioPortC"][13]] is True, (inv, repl)
    board = (out / "board.repl").resolve().as_posix()        # absolute: Renode resolves @paths from where it runs
    assert f"machine LoadPlatformDescription @{board}" in resc and "sysbus LoadELF @build/fw.elf" in resc, resc
    assert re.search(r"^showAnalyzer sysbus\.usart2$", resc, re.M) and "usart1" not in resc, resc
    assert set(res["leds"]) == {"D1", "D2"} and set(res["buttons"]) == {"SW1"}, res
    # the LM75B has no Renode class: its shipped register table models it (a part with neither is
    # said in not_modelled, not hidden: test_a_bus_part_with_no_model_is_said_until_a_table_is_given)
    assert [d["ref"] for d in res["attached"]] == ["U2"] and not res["not_modelled"], res


def test_renode_refuses_a_chip_it_cannot_run(work):
    """An RP2040 board: no Renode CPU file, so the export says so and lists what it supports
    rather than writing a board that would load the wrong chip. Catches: a silent fallback."""
    _n[0] += 1
    sch = create_project(str(work / f"rp{_n[0]}"), "rp")["schematic"]
    SC.add_symbol(sch, "MCU_RaspberryPi:RP2040", 100, 100, ref="U1", value="RP2040",
                  footprint="Package_DFN_QFN:QFN-56-1EP_7x7mm_P0.4mm_EP3.2x3.2mm")
    try:
        _F().export_renode(sch, str(work / "rp_sim"))
    except ValueError as e:
        assert "RP2040" in str(e) and "STM32F4" in str(e), e
        assert not (work / "rp_sim" / "board.repl").exists()
        return
    raise AssertionError("exported a board for a chip Renode cannot run")


def test_each_renode_has_a_configuration_and_history_of_its_own(work):
    """Catches: a history file shared by two Renodes, a relative folder read from Renode's own directory, a folder
    with a space or backslashes that Renode's configuration reads wrongly, the home folder not made."""
    from kicad_mcp import firmware as FW
    seen = set()
    for home in (work / "a" / "b", work / "with space"):
        args = FW.renode_args(home)
        assert args[:-2] == list(FW.RENODE_ARGS) and args[-2] == "--config", args
        config = Path(args[-1])
        assert config.is_absolute() and config.parent == home.resolve(), args
        section, line = config.read_text(encoding="utf-8").splitlines()
        name, _, history = line.partition(" = ")
        assert (section, name) == ("[general]", "history-path") and "\\" not in history, line
        assert Path(history).parent == home.resolve(), line
        seen.add(history)
    assert len(seen) == 2


def test_renode_cpu_file_per_chip(work):
    """Each supported part maps to its Renode CPU file, the most specific first. Catches: an
    STM32F429 given the plain F4 file, an F042 the generic F0 one, nRF52840 not supported."""
    F = _F()
    for part, want in (("STM32F401CCUx", "stm32f4"), ("STM32F429ZITx", "stm32f429"), ("STM32F412RGTx", "stm32f412"),
                       ("STM32F042K6Tx", "stm32f042"), ("STM32F030F4Px", "stm32f0"), ("STM32F103C8Tx", "stm32f103"),
                       ("STM32F746ZGTx", "stm32f746"), ("STM32H753ZITx", "stm32h753"),
                       ("STM32L072CZTx", "stm32l072"), ("nRF52840", "nrf52840"), ("RP2040", None)):
        assert F.renode_cpu(part) == want, (part, F.renode_cpu(part))


# ---------------------------------------------------------------------------- Renode: parts from register tables
TABLE_DIR = Path(__file__).resolve().parents[1] / "kicad_mcp" / "data" / "register_tables"
FIXTURE_URL = "https://example.com/fixture-datasheet.pdf"   # a well-formed link; never opened
RENODE_TIMEOUT_S = 180
MARK = "@@"                         # echoed before each monitor command, with its label
UNREAD = "unread"                   # the label of a command whose answer is not checked
# the `peripherals` tree: "U2 (LM75Stub)", then tree drawing and line breaks, then "Address: 72"
LM75B_ADDR = 0x48                   # LM75B: 1001 A2 A1 A0, all three on GND in _mcu
TI_LM75B = "https://www.ti.com/lit/ds/symlink/lm75b.pdf"           # KiCad's LM75B symbol's Datasheet (http there)
NXP_LM75B = "https://www.nxp.com/docs/en/data-sheet/LM75B.pdf"
DS1621_ADDR_ALL_HIGH = 0x4F         # 1001 A2 A1 A0 with the three tied to VCC
INA228_ADDR = 0x40                  # SLYS021A Table 7-2, A0 = A1 = GND
FIRMWARE_SPI = {"PB12": {"function": "GPIO_Output", "label": "RTD_CS"}, "PB13": {"function": "SPI2_SCK"},
                "PB14": {"function": "SPI2_MISO"}, "PB15": {"function": "SPI2_MOSI"}}


def _bus_parts(sch, ds_rail="+3V3"):
    """Three more bus parts on _mcu's board: U4 DS1621 on I2C1 (A0-A2 to ds_rail), U5 INA228 on
    I2C1 (A0 = A1 = GND), U6 MAX31865 on SPI2 (PB13 SCK, PB14 MISO, PB15 MOSI, CS on PB12)."""
    A = SC.add_symbol
    A(sch, "Sensor_Temperature:DS1621", 260, 130, ref="U4", value="DS1621", footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    A(sch, "Sensor_Energy:INA228", 260, 170, ref="U5", value="INA228", footprint="Package_SO:TSSOP-10_3x3mm_P0.5mm")
    for pin, net in (("U4.1", "SDA"), ("U4.2", "SCL"), ("U5.4", "SDA"), ("U5.5", "SCL"), ("U1.25", "RTD_CS"),
                     ("U1.26", "SPI_SCK"), ("U1.27", "SPI_MISO"), ("U1.28", "SPI_MOSI")):
        SC.label_pin(sch, pin, net)
    for pin, rail in (("U4.4", "GND"), ("U4.8", "+3V3"), ("U4.5", ds_rail), ("U4.6", ds_rail), ("U4.7", ds_rail),
                      ("U5.6", "+3V3"), ("U5.7", "GND"), ("U5.2", "GND"), ("U5.1", "GND")):
        SC.connect_power(sch, pin, rail)
    A(sch, "Sensor_Temperature:MAX31865xAP", 260, 220, ref="U6", value="MAX31865xAP", footprint="Package_SO:SSOP-20_5.3x7.2mm_P0.65mm")
    for pin, net in (("U6.14", "SPI_MOSI"), ("U6.15", "SPI_SCK"), ("U6.16", "RTD_CS"), ("U6.17", "SPI_MISO")):
        SC.label_pin(sch, pin, net)
    for pin, rail in (("U6.2", "+3V3"), ("U6.3", "+3V3"), ("U6.13", "GND"), ("U6.18", "GND"), ("U6.19", "GND")):
        SC.connect_power(sch, pin, rail)
    return sch


def _fixture_table(folder, part, bus, registers, **extra):
    """A register table written for these tests: it exercises the wiring only, its registers are
    not the named part's."""
    folder.mkdir(parents=True, exist_ok=True)
    t = {"part": part, "note": "test fixture: wiring only, not the part's register map", "bus": bus,
         "registers": registers, **extra}
    path = folder / f"{part.lower()}.json"
    path.write_text(json.dumps(t), encoding="utf-8")
    return path


def _ds1621_table(folder, **extra):
    straps = [{"pin": f"A{i}", "add": {"GND": 0, "VCC": 1 << i}} for i in range(3)]
    extra = {"i2c_address": "0x48", "straps": straps, "datasheet": FIXTURE_URL, **extra}
    return _fixture_table(folder, "DS1621", "i2c", [{"name": "TH", "offset": "0xA1", "width_bits": 16,
                                                     "reset": "0x0F00", "access": "rw"}], **extra)


def _spi_table(folder):
    return _fixture_table(folder, "MAX31865", "spi", [{"name": "CFG", "offset": 0, "width_bits": 8, "access": "rw"},
                                                      {"name": "HFT", "offset": 3, "width_bits": 16, "reset": "0xFFFF",
                                                       "access": "rw"}])


def _by_ref(res):
    return {d["ref"]: d for d in res["attached"]}


def test_lm75b_is_attached_from_its_makers_register_table(work):
    """KiCad's LM75B symbol is TI's part (its Datasheet field is TI's lm75b.pdf), so the board's
    LM75B on I2C1 (no Renode class) gets TI's 9-bit table: generated into out_dir, attached at its
    strap address 0x48 on i2c1, included by board.resc before the board is loaded, listed in
    attached with its table, not in not_modelled. With NXP's datasheet link in the field it gets
    NXP's 11-bit LM75B table; with no link it is refused, naming both tables. Catches: NXP's 11-bit
    model given to TI's 9-bit part (or the reverse), a guess between two makers' tables, the
    address from the table's base with the straps ignored, the .cs included after the board that
    names its class (Renode then cannot load the board), a part both attached and not modelled."""
    out = work / "sim"
    sch = _mcu(work)
    fw = _write(work, GOOD, "ioc")
    res = _F().export_renode(sch, str(out), firmware=fw)
    u2 = _by_ref(res)["U2"]
    assert (u2["cls"], u2["bus"], u2["addr"], u2["model"]) == ("I2C.LM75Stub", "i2c1", LM75B_ADDR, "register_table"), u2
    assert Path(u2["table"]) == TABLE_DIR / "lm75.json" and u2["datasheet"] == TI_LM75B, u2
    code = Path(u2["code"])
    assert code == (out / "LM75Stub.cs").resolve() and res["includes"] == [code.as_posix()], (u2, res["includes"])
    assert "public class LM75Stub : II2CPeripheral" in code.read_text(encoding="utf-8")
    repl = (out / "board.repl").read_text(encoding="utf-8")
    assert re.search(r"^U2: I2C\.LM75Stub @ i2c1 0x48$", repl, re.M), repl
    resc = (out / "board.resc").read_text(encoding="utf-8").splitlines()
    inc = resc.index(f"include @{code.as_posix()}")
    assert inc < resc.index("mach create $name") < next(i for i, ln in enumerate(resc) if "LoadPlatformDescription" in ln), resc
    assert not any(u.startswith("U2") for u in res["not_modelled"]), res

    SC.set_symbol_field(sch, "U2", "Datasheet", NXP_LM75B)
    u2 = _by_ref(_F().export_renode(sch, str(work / "nxp"), firmware=fw))["U2"]
    assert (u2["cls"], Path(u2["table"]).name) == ("I2C.LM75BStub", "lm75b.json"), u2
    SC.set_symbol_field(sch, "U2", "Datasheet", "")
    res = _F().export_renode(sch, str(work / "unknown"), firmware=fw)
    assert "U2" not in _by_ref(res), res["attached"]
    why = next(u for u in res["not_modelled"] if u.startswith("U2: "))
    assert "lm75.json: Texas Instruments" in why and "lm75b.json: NXP" in why and "Manufacturer" in why, why


def _table_of(tables, name, fields=None):
    """The file name of the table a part called name (value and symbol) gets, or (None, why)."""
    from kicad_mcp import renode_parts as RP
    e, why = RP.match_table({"value": name, "lib": f"x:{name}", "fields": fields or {}}, tables)
    return Path(e["path"]).name if e else (None, why and why.split(":")[0])


def test_register_tables_match_by_part_number_and_maker(work):
    """Tables match part numbers as Renode classes do (one variant letter or digit is another part,
    an ordering code is the same part), a table that lists its ordering codes matches no other, the
    longest part number a name starts with wins, and one part number in two makers' tables is
    settled by the part's Datasheet link or Manufacturer field. Catches: NXP's LM75BD served TI's
    LM75 through the ordering-code rule, NXP's 11-bit LM75A served the 9-bit LM75 (LM75ADP), TI's
    LM75BIM-3 / LM75BIMM-5/NOPB served NXP's 11-bit LM75B, a guess between makers, prefix
    matching (LM751, XLM75B), names that match two tables taken as one."""
    from kicad_mcp import renode_parts as RP
    tables = RP.load_register_tables()
    assert {"LM75", "LM75B"} <= set(tables), sorted(tables)
    ti, nxp = "lm75.json", "lm75b.json"
    for name, want in (("LM75", ti), ("LM75C", ti), ("LM75BIM-3", ti), ("LM75BIMM-5/NOPB", ti), ("LM75CIMX-3/NOPB", ti),
                       ("LM75BD", nxp), ("LM75BD,118", nxp), ("LM75BDP", nxp),
                       ("LM75ADP", (None, None)), ("LM75A", (None, None)), ("LM751", (None, None)),
                       ("XLM75B", (None, None)), ("TMP102AIDRLR", "tmp102.json"), ("TMP1021", (None, None))):
        assert _table_of(tables, name) == want, (name, _table_of(tables, name))
    two = (None, "LM75B is the part number of more than one maker's register table (lm75.json")
    for fields, want in (({}, two), ({"Datasheet": TI_LM75B}, ti), ({"Datasheet": "http://www.ti.com/lit/ds/symlink/lm75b.pdf"}, ti),
                         ({"Datasheet": NXP_LM75B}, nxp), ({"Manufacturer": "Texas Instruments Inc."}, ti),
                         ({"MFR": "TI"}, ti), ({"Manufacturer": "NXP Semiconductors"}, nxp),
                         ({"Manufacturer": "Timex"}, two), ({"Datasheet": "https://example.com/lm75b.pdf"}, two),
                         ({"Datasheet": "~"}, two)):
        assert _table_of(tables, "LM75B", fields) == want, (fields, _table_of(tables, "LM75B", fields))
    e, why = RP.match_table({"value": "LM75", "lib": "x:LM75BD", "fields": {}}, tables)
    assert e is None and "different register tables" in why, why
    e, _ = RP.match_table({"value": "LM75B", "lib": "x:LM75B", "fields": {"MPN": "LM75BIMM-3/NOPB"}}, tables)
    assert Path(e["path"]).name == ti, e                # the order code settles what the bare number cannot


def test_class_matching_takes_the_longest_part_number(work):
    """Renode classes match by the same rule: the longest class token a name starts with decides,
    and a shorter one does not win through the ordering-code rule. Catches: a name taken for a
    shorter token when a longer one starts it (LM75BD read as LM75 + ordering code BD when LM75B
    is known: D alone is a variant letter of LM75B, so no match); a part whose names match two
    classes given one of them; a table whose part number is too short to match safely loaded."""
    from kicad_mcp import renode_parts as RP
    for name, want in (("TMP108AIYFFR", "TMP108"), ("LIS2DW12TR", "LIS2DW12"), ("LM74CIM-3", "LM74"), ("LM741", None),
                       ("SI7021-A20", "SI70xx"), ("LM75B", None)):
        assert RP.match_name(name) == want, (name, RP.match_name(name))
    toks = [("LM75", "part"), ("LM75B", "part")]
    assert RP._lead("LM75BD", toks) == [] and RP._lead("LM75BDP", toks) == [("LM75B", "part")]
    assert RP._lead("LM75XY", toks) == [("LM75", "part")]
    assert RP.match_part({"value": "BME280", "lib": "x:BME280", "fields": {"MPN": "SHT21"}})[2] == (
        "names match different Renode classes: BME280/BME280 -> I2C.BME280; SHT21 -> I2C.SHT21")
    (work / "short.json").write_text(json.dumps({"part": "TMP4X", "bus": "i2c", "parts": ["TMP4X", "TM"],
                                                 "registers": [{"name": "T", "offset": 0, "width_bits": 8, "access": "r"}]}),
                                         encoding="utf-8")
    try:
        RP.load_register_tables(extra=str(work / "short.json"))
    except ValueError as e:
        assert "short.json" in str(e) and "'TM'" in str(e) and "too short" in str(e), e
    else:
        raise AssertionError("loaded a table whose part number TM would match half the catalogue")


def test_renode_models_lists_what_the_export_can_simulate(work):
    """list(renode_models) answers, before a board exists, what export_renode can run: every CPU
    file it maps an MCU to (with that file's I2C / SPI controllers), every Renode bus class and
    shipped register table; and, for one part number, the CPU file, classes or table the export
    would give it, or why none. Catches: a list kept apart from export_renode's own (a chip listed
    that the export refuses, or the reverse), a table or class missing from the list, a lookup
    that guesses between two makers' tables instead of saying why."""
    F = _F()
    from kicad_mcp import renode_parts as RP
    out = F.list_renode_models()
    assert [(m["cpu"], m["part_numbers"]) for m in out["mcus"]] == [(f, p) for p, f in F.RENODE_CPUS], out["mcus"]
    f4 = next(m for m in out["mcus"] if m["cpu"] == "stm32f4")
    assert f4["i2c"] == ["i2c1", "i2c2", "i2c3"] and f4["spi"] == ["spi1", "spi2", "spi3"], f4
    assert {t["part"] for t in out["register_tables"]} == {e["table"]["part"] for e in RP.load_register_tables().values()}
    assert {c["part"] for c in out["renode_classes"]} == set(RP._tokens()), out["renode_classes"]
    assert {"part": "TMP108", "classes": ["Sensors.TMP108"], "bus": ["i2c"]} in out["renode_classes"]
    for part, cpu in (("STM32F411CEU6", "stm32f4"), ("STM32F429ZITx", "stm32f429"), ("nRF52840", "nrf52840"), ("RP2040", None)):
        got = F.list_renode_models(part)
        assert (got["mcu"] or {}).get("cpu") == cpu == F.renode_cpu(part), (part, got)
    assert F.list_renode_models("RP2040")["why"].startswith("no Renode CPU file"), F.list_renode_models("RP2040")
    assert F.list_renode_models("TMP108AIYFFR")["renode_classes"] == ["Sensors.TMP108"]
    ti = F.list_renode_models("LM75BIMM-5/NOPB")["register_table"]
    assert (Path(ti["path"]).name, ti["maker"], ti["bus"]) == ("lm75.json", "Texas Instruments", "i2c"), ti
    both = F.list_renode_models("LM75B")
    assert both["register_table"] is None and "lm75.json" in both["why"] and "lm75b.json" in both["why"], both


def test_a_bus_part_with_no_model_is_said_until_a_table_is_given(work):
    """The DS1621 has neither a Renode class nor a shipped table: not_modelled says so. Given a
    table (the register_tables argument, or the project's register_tables folder) it is attached
    at its strap address 0x4F with its table's datasheet link; the INA228 keeps its Renode class
    though a table of that name is given; an SPI part from a table sits behind its controller's
    chip-select multiplexer on the GPIO its CS is wired to. A table whose address clashes with a
    part already there, or a table with no address, is refused with the reason. Catches: a part
    with no model dropped silently, a user's table ignored, the straps ignored (0x48), a table
    overriding a real Renode model, an SPI part put straight on the controller, two parts on one
    address."""
    sch = _bus_parts(_mcu(work))
    fw = _write(work, _edit(GOOD, **FIRMWARE_SPI), "json")
    res = _F().export_renode(sch, str(work / "plain"), firmware=fw)
    assert set(_by_ref(res)) == {"U2", "U5"} and _by_ref(res)["U5"]["cls"] == "Sensors.INA228", res["attached"]
    assert "U4: no Renode model or register table for DS1621 on I2C1" in res["not_modelled"], res["not_modelled"]
    assert any(u.startswith("U6: no Renode model or register table for MAX31865xAP on SPI2") for u in res["not_modelled"]), res

    mine = work / "my_tables"
    _ds1621_table(mine)
    _spi_table(mine)
    _fixture_table(mine, "INA228", "i2c", [{"name": "R", "offset": 0, "width_bits": 8, "access": "r"}], i2c_address="0x40")
    out = work / "tables"
    res = _F().export_renode(sch, str(out), firmware=fw, register_tables=str(mine))
    got = _by_ref(res)
    assert set(got) == {"U2", "U4", "U5", "U6"} and not res["not_modelled"], (res["attached"], res["not_modelled"])
    u4, u5, u6 = got["U4"], got["U5"], got["U6"]
    assert (u4["cls"], u4["bus"], u4["addr"], u4["datasheet"]) == ("I2C.DS1621Stub", "i2c1", DS1621_ADDR_ALL_HIGH, FIXTURE_URL), u4
    assert Path(u4["table"]) == (mine / "ds1621.json").resolve(), u4
    assert (u5["cls"], u5["addr"]) == ("Sensors.INA228", INA228_ADDR) and "model" not in u5, u5
    assert (u6["cls"], u6["bus"], u6["addr"], u6["cs"], u6["model"]) == ("SPI.MAX31865Stub", "spi2_cs", 0, "PB12", "register_table"), u6
    repl = (out / "board.repl").read_text(encoding="utf-8")
    for line in ("U4: I2C.DS1621Stub @ i2c1 0x4f", "spi2_cs: SPI.SPIMultiplexer @ spi2", "U6: SPI.MAX31865Stub @ spi2_cs 0"):
        assert re.search(rf"^{re.escape(line)}$", repl, re.M), (line, repl)
    assert re.search(r"^gpioPortB:\n(?:    .*\n)*?    12 -> spi2_cs@0$", repl, re.M), repl
    assert f"// Datasheet: {FIXTURE_URL}" in (out / "DS1621Stub.cs").read_text(encoding="utf-8")
    assert sorted(Path(c).name for c in res["includes"]) == ["DS1621Stub.cs", "LM75Stub.cs", "MAX31865Stub.cs"], res

    _ds1621_table(Path(sch).parent / "register_tables")            # the project's own folder: no argument needed
    res = _F().export_renode(sch, str(work / "project"), firmware=fw)
    assert _by_ref(res)["U4"]["addr"] == DS1621_ADDR_ALL_HIGH, res

    clash = work / "clash"
    _ds1621_table(clash, straps=[])                                # no straps: the table's 0x48, which U2 holds
    res = _F().export_renode(sch, str(work / "clash_out"), firmware=fw, register_tables=str(clash / "ds1621.json"))
    assert "U4: i2c1 address 0x48 already taken by U2" in res["not_modelled"], res["not_modelled"]
    bare = work / "bare"
    _fixture_table(bare, "DS1621", "i2c", [{"name": "R", "offset": 0, "width_bits": 8, "access": "r"}])
    res = _F().export_renode(sch, str(work / "bare_out"), firmware=fw, register_tables=[str(bare)])
    assert any(u.startswith("U4: I2C address of I2C.DS1621Stub unknown") for u in res["not_modelled"]), res["not_modelled"]


def test_table_parts_off_the_bus_on_the_wrong_bus_and_sharing_a_table(work):
    """A part a table matches but that reaches no MCU bus, or reaches an I2C bus with a table that
    speaks SPI only (the shipped LIS3DH table, on a LIS3DH wired for I2C), is listed in
    not_modelled saying which; two parts of one table get one generated model, which both entries
    name and board.resc includes once; an MMIO table in the folder is no board part and is skipped.
    Catches: a table part dropped silently when it is off the bus, an SPI-only model attached to an
    I2C controller (Renode would refuse the board), one table's .cs generated and included twice (a
    second definition of the class), an MMIO block taken for a board part."""
    from kicad_mcp import renode_parts as RP
    sch = _bus_parts(_mcu(work))
    A = SC.add_symbol
    A(sch, "Sensor_Motion:LIS3DH", 320, 130, ref="U7", value="LIS3DH", footprint="Package_LGA:LGA-16_3x3mm_P0.5mm_LayoutBorder3x5y")
    for pin, net in (("U7.4", "SCL"), ("U7.6", "SDA")):              # SPC / SDI: the LIS3DH's I2C wiring
        SC.label_pin(sch, pin, net)
    A(sch, "Sensor_Temperature:DS1621", 320, 170, ref="U8", value="DS1621", footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    for pin, net in (("U8.1", "SDA"), ("U8.2", "SCL")):
        SC.label_pin(sch, pin, net)
    SC.set_symbol_field(sch, "U8", "I2C_ADDR", "0x4C")
    A(sch, "Sensor_Temperature:DS1621", 320, 210, ref="U9", value="DS1621", footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    mine = work / "my_tables"
    _ds1621_table(mine)
    _fixture_table(mine, "BLOCK", "mmio", [{"name": "R", "offset": 0, "width_bits": 32, "access": "rw"}])
    assert "BLOCK" not in RP.load_register_tables(extra=str(mine)) and "DS1621" in RP.load_register_tables(extra=str(mine))
    out = work / "out"
    res = _F().export_renode(sch, str(out), firmware=_write(work, _edit(GOOD, **FIRMWARE_SPI), "json"),
                             register_tables=str(mine))
    got = _by_ref(res)
    assert "U9: matches register table ds1621.json but is on no MCU I2C/SPI bus" in res["not_modelled"], res["not_modelled"]
    assert "U7: on I2C1 (I2C); register table lis3dh.json speaks SPI only" in res["not_modelled"], res["not_modelled"]
    assert "U7" not in got and "U9" not in got, got
    u4, u8 = got["U4"], got["U8"]
    assert (u4["addr"], u8["addr"]) == (DS1621_ADDR_ALL_HIGH, 0x4C) and u4["code"] == u8["code"], (u4, u8)
    assert [Path(c).name for c in res["includes"]].count("DS1621Stub.cs") == 1, res["includes"]
    resc = (out / "board.resc").read_text(encoding="utf-8")
    assert resc.count("DS1621Stub.cs") == 1, resc


def test_a_broken_register_table_is_refused_naming_its_file(work):
    """A user's table that does not load stops the export with the file's name rather than
    leaving the part out unexplained, a malformed one (a register that is not an object) too; a
    register_tables path that does not exist is an error. Catches: a typo in a table hidden as 'no
    model', a malformed table crashing the export with an AttributeError that names no file, a
    mistyped folder silently ignored."""
    sch = _mcu(work)
    bad = _fixture_table(work / "bad", "DS1621", "i2c", [{"name": "R", "offset": 0, "width_bits": 12, "access": "r"}])
    junk = _fixture_table(work / "junk", "DS1621", "i2c", ["R"])        # a register that is not an object
    for arg, err, words in ((str(bad), ValueError, "ds1621.json"), (str(junk), ValueError, "ds1621.json: registers"),
                            (str(work / "nowhere"), FileNotFoundError, "nowhere")):
        try:
            _F().export_renode(sch, str(work / "out"), register_tables=arg)
        except err as e:
            assert words in str(e), e
            continue
        raise AssertionError(f"exported with register_tables={arg}")


def _renode_or_skip():
    """Renode's executable, or the test is skipped: Renode is optional, as KiCad is not."""
    try:
        return _F().renode_exe()
    except FileNotFoundError as e:
        raise unittest.SkipTest(str(e)) from e


def _monitor(exe, work, board_resc, commands):
    """Run board_resc and then commands in Renode's monitor, headless; return Renode's output and
    {label: [bytes]} for each ('label', command) pair whose answer is a byte list."""
    lines = [f"include @{Path(board_resc).resolve().as_posix()}", "peripherals"]
    for label, cmd in commands:                     # an unlabelled answer goes under UNREAD, then dropped
        lines += [f'echo "{MARK}{label or UNREAD}"', cmd]
    script = work / "probe.resc"
    script.write_text("\n".join(lines + ["quit"]) + "\n", encoding="utf-8")
    r = subprocess.run([str(exe), *_F().RENODE_ARGS, str(script)], cwd=exe.parent, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, timeout=RENODE_TIMEOUT_S)
    log = r.stdout + r.stderr
    got, cur = {}, None
    for ln in log.splitlines():
        m = re.search(re.escape(MARK) + r"(\w+)", ln)
        if m:
            cur = m.group(1)
            continue
        if cur and re.fullmatch(r"(?:0x[0-9A-F]{2},?\s*)+", ln.strip()):
            got.setdefault(cur, []).extend(int(b, 16) for b in re.findall(r"0x[0-9A-F]{2}", ln))
    got.pop(UNREAD, None)
    return log, got


def test_board_with_table_models_loads_and_answers_in_renode(work):
    """The exported board.resc runs in headless Renode: the generated LM75Stub (TI's LM75B, the
    KiCad symbol's part) compiles, sits on i2c1 at address 72 (0x48), and its temperature register
    reads 25 C (0x19 0x00) at reset and 30.125 C as 0x1E 0x00 (9-bit: NXP's 11-bit LM75B would give
    0x1E 0x20); the DS1621 fixture and the SPI part behind its chip-select multiplexer answer their
    reset values. Catches: generated C# that does not compile, the .cs included after the board
    (unknown type), the model on another controller or address, NXP's table used for TI's LM75B, an
    SPI model unreachable through the multiplexer."""
    exe = _renode_or_skip()
    sch = _bus_parts(_mcu(work))
    mine = work / "my_tables"
    _ds1621_table(mine)
    _spi_table(mine)
    out = work / "sim"
    res = _F().export_renode(sch, str(out), firmware=_write(work, _edit(GOOD, **FIRMWARE_SPI), "json"),
                             register_tables=str(mine))
    assert {"U2", "U4", "U6"} <= set(_by_ref(res)), res
    u2, u4, u6 = "sysbus.i2c1.U2", "sysbus.i2c1.U4", "sysbus.spi2.spi2_cs.U6"
    cmds = [(None, f"{u2} Write [0x00]"), (None, f"{u2} FinishTransmission"), ("temp25", f"{u2} Read 2"),
            (None, f"{u2} Temperature 30.125"), (None, f"{u2} Write [0x00]"), (None, f"{u2} FinishTransmission"),
            ("temp30", f"{u2} Read 2"),
            (None, f"{u4} Write [0xA1]"), (None, f"{u4} FinishTransmission"), ("th", f"{u4} Read 2"),
            (None, f"{u6} Transmit 0x83"), ("hft_hi", f"{u6} Transmit 0x00"), ("hft_lo", f"{u6} Transmit 0x00"),
            (None, f"{u6} FinishTransmission")]
    log, got = _monitor(exe, work, res["resc"], cmds)
    assert not re.search(r"\[ERROR\]|There was an error", log), log[-3000:]
    assert re.search(r"U2 \(LM75Stub\)[^A-Za-z]*Address: 72\b", log), log[-3000:]
    assert re.search(r"U4 \(DS1621Stub\)[^A-Za-z]*Address: 79\b", log), log[-3000:]
    assert got == {"temp25": [0x19, 0x00], "temp30": [0x1E, 0x00], "th": [0x0F, 0x00],
                   "hft_hi": [0xFF], "hft_lo": [0xFF]}, (got, log[-3000:])
