"""check(firmware_pins) fails a pin setup that the chip or the board can't work with, and says nothing of one that is right.

Of 24 mistakes put into an STM32F411 board's pin file, 16 passed without a word: functions the pin doesn't have, a flash chip's data
lines swapped, a pull against the button, an output on it, 200 MHz on a chip for 100. Which function is where is in ST's datasheet
DS10314, table 9; the mistakes below are written from it, not from what the check knows.
"""
from __future__ import annotations

import json
import struct

import pytest

from kicad_mcp.sim import fw_pin_rules as R
from kicad_mcp.sim.firmware import _Sch, check_firmware_pins
from kicad_mcp.sch.netlist import pin_alternates
from fw_boards import board, clean, once
from quality import properties as P

F411 = "MCU_ST_STM32F4:STM32F411CEUx"
CLEAN = {"PA4": "GPIO_Output", "PA5": "SPI1_SCK", "PA6": "SPI1_MISO", "PA7": "SPI1_MOSI", "PA9": "USART1_TX", "PA10": "USART1_RX", "PB0": "GPIO_Input",
         "PB1": "TIM3_CH4", "PC13": "GPIO_Output", "PB6": "I2C1_SCL", "PB7": "I2C1_SDA", "PA13": "SYS_JTMS-SWDIO", "PA14": "SYS_JTCK-SWCLK", "PA0": "ADC1_IN0"}


@pytest.fixture(scope="module", autouse=True)
def _tidy():
    yield
    clean()


def _board() -> str:
    """An F411 with a flash chip, the button and LEDs of fw_boards, a sensor on I2C, a serial header and a programmer's."""
    nets = {"FCS": "U3.1", "FCK": "U3.6", "FDO": "U3.2", "FDI": "U3.5", "SWDIO": "J3.1", "SWCLK": "J3.2", "GND": "U3.4 J3.3 U1.VSS U1.VSSA", "+3V3": "U3.8 U1.VDD U1.VDDA"}
    pins = {"FCS": "PA4", "FCK": "PA5", "FDO": "PA6", "FDI": "PA7", "MCU_TX": "PA9", "MCU_RX": "PA10", "BTN": "PB0", "LED_R": "PB1", "LED_G": "PC13",
            "SCL": "PB6", "SDA": "PB7", "SWDIO": "PA13", "SWCLK": "PA14", "AUX": "PA0"}
    return once("f411 rules", lambda: board(F411, "STM32F411CEU6", pins, {"U3": ("Memory_Flash:W25Q32JVSS", "W25Q32JVSS"),
                                                                         "J3": ("Connector_Generic:Conn_01x03", "SWD")}, nets))


def _file(work, change: dict | None = None, **top) -> str:
    pins = {p: {"function": f} for p, f in CLEAN.items()}
    pins["PB0"]["pull"] = "up"
    for p, d in (change or {}).items():
        pins[p] = {**pins.get(p, {}), **d}
        pins[p] = {k: v for k, v in pins[p].items() if v}
    f = work / "pins.json"
    f.write_text(json.dumps({"mcu": "STM32F411CEU6", "sysclk_hz": 96_000_000, "apb1_prescaler": 2, **top, "pins": pins}), encoding="utf-8")
    return str(f)


# what is wrong, the change to the pin file, its other keys, the check that fails and the pin it names
WRONG = {
    "a function of another pin (USART2_TX is on PA2)": ({"PA9": {"function": "USART2_TX"}}, {}, "function", "PA9"),
    "PB1 is TIM1's CH3N, not its CH1": ({"PB1": {"function": "TIM1_CH1"}}, {}, "function", "PB1"),
    "PC13 has no timer": ({"PC13": {"function": "TIM3_CH1"}}, {}, "function", "PC13"),
    "I2C2 is not on PB6": ({"PB6": {"function": "I2C2_SCL"}}, {}, "function", "PB6"),
    "SPI2 is not on PA5": ({"PA5": {"function": "SPI2_SCK"}}, {}, "function", "PA5"),
    "a line that I2C hasn't got": ({"PB7": {"function": "I2C1_FOO"}}, {}, "function", "PB7"),
    "the chip has no USART3": ({"PA9": {"function": "USART3_TX"}}, {}, "function", "PA9"),
    "PA0 is ADC channel 0": ({"PA0": {"function": "ADC1_IN5"}}, {}, "function", "PA0"),
    "one function on two pins": ({"PB6": {"function": "USART1_TX"}}, {}, "function", "PA9"),
    "the flash chip's data lines swapped": ({"PA6": {"function": "SPI1_MOSI"}, "PA7": {"function": "SPI1_MISO"}}, {}, "role", "PA6"),
    "the clock into the flash chip's data": ({"PA7": {"function": "SPI1_SCK"}}, {}, "role", "PA7"),
    "an output on the flash chip's answer": ({"PA6": {"function": "GPIO_Output"}}, {}, "direction", "PA6"),
    "an output on the button": ({"PB0": {"function": "GPIO_Output", "pull": None}}, {}, "direction", "PB0"),
    "an LED on an input": ({"PC13": {"function": "GPIO_Input"}}, {}, "direction", "PC13"),
    "the programmer's line taken": ({"PA13": {"function": "GPIO_Output"}}, {}, "direction", "PA13"),
    "the button pulled the way it is pressed": ({"PB0": {"pull": "down"}}, {}, "pull", "PB0"),
    "SCL pulled down": ({"PB6": {"pull": "down"}}, {}, "pull", "PB6"),
    "200 MHz on a chip for 100": ({}, {"sysclk_hz": 200_000_000, "apb1_prescaler": 4}, "clock", None),
    "APB1 at 96 MHz, which takes 50": ({}, {"apb1_prescaler": 1}, "clock", None),
}


def test_each_mistake_fails_by_its_own_check(work):
    """Catches: one of these let through, or failed without naming its pin; and a check that already fails the board as it should be."""
    sch = _board()

    def check(name):
        change, top, *_ = WRONG.get(name, ({}, {}))
        out = check_firmware_pins(sch, _file(work, change, **top))
        bad = "; ".join(f"[{f['check']} {f['pin']}] {f['why']}" for f in out["findings"])
        assert out["passed"] and not out["findings"] and not out["warnings"] and not out["unknown"], bad or (out["warnings"], out["unknown"])

    names = iter(sorted(WRONG))
    P.catches(check, lambda rng: "clean", break_it=lambda _: next(names), named=lambda n: [f"[{WRONG[n][2]} {WRONG[n][3]}]"], seeds=range(len(WRONG)))


def test_right_setups_spelled_otherwise_are_not_called_wrong(work):
    """Names as CubeMX, Zephyr, Arduino and people write them, pins used in rarer ways. Catches: a false alarm for each."""
    sch = _board()
    for change in ({"PA9": {"function": "UART1_TX"}}, {"PA0": {"function": "TIM2_CH1_ETR"}}, {"PA0": {"function": "ADC_IN0"}}, {"PA0": {"function": "adc1_in0"}},
                   {"PA13": {"function": "DEBUG_JTMS-SWDIO"}}, {"PB0": {"function": "GPIO_EXTI0"}}, {"PA0": {"function": "SYS_WKUP"}}, {"PB1": {"function": "TIM1_CH3N"}},
                   {"PA7": {"function": "I2S1_SD"}}, {"PA0": {"function": "GPIO_Analog"}}):
        out = check_firmware_pins(sch, _file(work, change))
        assert out["passed"] and not out["findings"] and not out["unknown"], (change, out["findings"], out["unknown"])


def test_what_the_data_does_not_know_is_not_checked_by_name(work):
    """Catches: a name of the user's own called wrong, or passed without a word; a chip without pin data that looks checked."""
    out = check_firmware_pins(_board(), _file(work, {"PB1": {"function": "PWM"}, "PA0": {"function": "SENSE_IN"}}))
    said = [u["why"] for u in out["unknown"] if u["check"] == "function"]
    assert out["passed"] and len(said) == 1 and "PB1 PWM" in said[0] and "PA0 SENSE_IN" in said[0], out
    sch = board("MCU_Nordic:nRF52840", "nRF52840", {"SCL": "P0.27", "SDA": "P0.26"})
    f = work / "n.json"
    f.write_text(json.dumps({"mcu": "nRF52840", "sysclk_hz": 64_000_000, "pins": {"P0.27": {"function": "TWIM0_SCL"}, "P0.26": {"function": "TWIM0_SDA"}}}), encoding="utf-8")
    out = check_firmware_pins(sch, str(f))
    assert out["findings"] == [] and {u["check"] for u in out["unknown"]} == {"function", "clock"}, out


def test_the_functions_are_the_makers(work):
    """Pins and functions of six parts from their datasheets' pin tables. Catches: a chip's table read for another, a unit's number lost."""
    has = {("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6"): ({"PB0": "TIM3_CH3", "PA9": "USART1_TX", "PB10": "I2C2_SCL"}, {"PB0": "TIM3_CH4", "PA9": "USART2_TX"}),
           ("MCU_ST_STM32F0:STM32F072CBTx", "STM32F072CBT6"): ({"PA0": "ADC_IN0", "PB13": "I2C2_SCL", "PA11": "USB_DM"}, {"PA0": "ADC_IN1", "PA10": "USB_DM"}),
           ("MCU_ST_STM32H7:STM32H753VITx", "STM32H753VIT6"): ({"PB1": "TIM3_CH4", "PA0": "ADC1_IN16"}, {"PB1": "TIM3_CH1", "PA0": "ADC1_IN0"}),
           ("MCU_RaspberryPi:RP2040", "RP2040"): ({"GPIO4": "I2C0_SDA", "GPIO0": "UART0_TX", "GPIO19": "SPI0_TX"}, {"GPIO4": "I2C1_SDA", "GPIO1": "UART0_TX"}),
           ("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU"): ({"PD1": "USART0_TX", "PC5": "TWI_SCL", "PB3": "SPI_MOSI"}, {"PD1": "USART0_RX", "PC4": "TWI_SCL"})}
    for (lib, value), (right, wrong) in has.items():
        S = _Sch(board(lib, value, {}), None)
        there = R.functions(S, pin_alternates(S.schematic, lib))
        assert {p: f for p, f in right.items() if not any(R._same(R._known(f), k) for k in there[p])} == {}, value
        assert {p: f for p, f in wrong.items() if any(R._same(R._known(f), k) for k in there[p])} == {}, value


def test_a_function_that_create_does_not_set_up_is_still_kept(work):
    """A PWM pin or an ADC input settled by the caller: board.c sets none up, and the pin file has it all the same, so that the check, the bench
    and the simulator know. Catches: it refused as if the chip hadn't got it; a function that it hasn't got taken; a potentiometer's pin,
    which create calls GPIO_Analog, without a voltage on the bench."""
    from kicad_mcp.sim import bench as B
    from kicad_mcp.sim.bench_worker import plan_worker
    from kicad_mcp.sim.fw_create import create_firmware
    elf = work / "empty.elf"                # for the simulators that ask it for fuses
    elf.write_bytes(b"\x7fELF\x01\x01\x01".ljust(16, b"\0") + struct.pack("<2H5I6H", 2, 83, 1, 0, 0, 0, 0, 52, 32, 0, 40, 0, 0))
    for lib, value, function, pin, other in (("MCU_ST_STM32F0:STM32F072CBTx", "STM32F072CBT6", "TIM3_CH3", "PB0", "TIM3_CH4"), ("MCU_ST_STM32F0:STM32F072CBTx", "STM32F072CBT6", "ADC_IN1", "PA1", "ADC_IN2"),
                                              ("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU", "ADC0", "PC0", "ADC1"), ("MCU_RaspberryPi:RP2040", "RP2040", "ADC1", "GPIO27", "ADC0")):
        sch = board(lib, value, {"AUX": pin})
        with pytest.raises(ValueError, match=f"has no {other} there"):
            create_firmware(sch, str(work / "no"), pins={pin: other})
        for as_, analog in ((function, "ADC" in function), ("GPIO_Analog", True)):
            made = create_firmware(sch, str(work / f"{pin}{as_}"), pins={pin: as_})
            file = work / f"{pin}{as_}" / "pins.json"
            assert json.loads(file.read_text(encoding="utf-8"))["pins"][pin]["function"] == as_, made["pins"]
            assert not check_firmware_pins(sch, str(file))["findings"]
            plan = B.plan_bench(sch, str(work / "b"), str(file)) if value.startswith("STM32") else plan_worker(sch, str(elf), str(file))
            assert (pin in {a["pin"] for a in plan["analog"]}) is analog, (value, as_, plan["analog"])
