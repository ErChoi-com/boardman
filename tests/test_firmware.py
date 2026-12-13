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
import re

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
    assert any("U2" in u for u in res["not_modelled"]), res      # the LM75B has no model: said, not hidden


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


def test_renode_cpu_file_per_chip(work):
    """Each supported part maps to its Renode CPU file, the most specific first. Catches: an
    STM32F429 given the plain F4 file, an F042 the generic F0 one, nRF52840 not supported."""
    F = _F()
    for part, want in (("STM32F401CCUx", "stm32f4"), ("STM32F429ZITx", "stm32f429"), ("STM32F412RGTx", "stm32f412"),
                       ("STM32F042K6Tx", "stm32f042"), ("STM32F030F4Px", "stm32f0"), ("STM32F103C8Tx", "stm32f103"),
                       ("STM32F746ZGTx", "stm32f746"), ("STM32H753ZITx", "stm32h753"),
                       ("STM32L072CZTx", "stm32l072"), ("nRF52840", "nrf52840"), ("RP2040", None)):
        assert F.renode_cpu(part) == want, (part, F.renode_cpu(part))
