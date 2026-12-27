"""run_firmware says when an STM32 program works in Renode only: a clock never turned on, a pin or its alternate function set wrong, a baud
rate register that makes no rate, a program that ended in a fault or in an interrupt without a handler.

Renode's models answer without any of that, so the commonest slip on these chips, a forgotten clock enable, ran with errors: []. The bits
and offsets below are written from the reference manuals; the runs use the bare firmware of test_stm32_clocks.py.
"""
from __future__ import annotations

import shutil
import subprocess

import pytest

from kicad_mcp.sim import firmware as F, stm32_setup as U
from kicad_mcp.sim.fw_chips import chip_of, clock_enables, rcc_address
from fw_boards import board
from test_stm32_clocks import CHIPS, LD, _made
from quality import properties as P


@pytest.mark.parametrize("chip", CHIPS)
def test_a_clock_never_turned_on_is_an_error(work, chip):
    """The ports' and APB1's enables left out, APB2's not. Catches: a family whose clock registers aren't read (Renode's F1 has none, an F0's and
    an H7's give nothing back), the error said of the timer that has its clock."""
    sch, pins, elf = _made(work, chip, "", "-DFORGET")
    out = F.run_firmware(sch, elf, pins, seconds=0.02, out_dir=str(work / "r"))
    said = {e.split(":")[0] for e in out["errors"]}
    assert said == {"GPIOA", "GPIOB", "TIM2", "TIM3"}, out["errors"]
    assert all("never turned" in e for e in out["errors"]), out["errors"]


def test_the_enable_bits_are_the_manuals():
    """Catches: a bit or an offset read wrong out of ST's headers (an F1's have no offsets written beside them)."""
    want = {"stm32f0": (0x40021000, {"GPIOA": (0x14, 17), "USART1": (0x18, 14), "I2C1": (0x1C, 21)}), "stm32f1": (0x40021000, {"GPIOC": (0x18, 4), "USART2": (0x1C, 17)}),
            "stm32f4": (0x40023800, {"GPIOB": (0x30, 1), "USART1": (0x44, 4), "SPI2": (0x40, 14)}), "stm32f7": (0x40023800, {"USART1": (0x44, 4), "TIM3": (0x40, 1)}),
            "stm32h7": (0x58024400, {"GPIOA": (0xE0, 0), "I2C1": (0xE8, 21), "SPI1": (0xF0, 12)}), "stm32l0": (0x40021000, {"GPIOA": (0x2C, 0), "USART1": (0x34, 14), "LPUART1": (0x38, 18)})}
    for series, (rcc, units) in want.items():
        assert rcc_address(series) == rcc and {u: clock_enables(series)[u][1:] for u in units} == units, series


# value -> the pins of a set-up: {pin: (function, alternate function)} from the datasheets' alternate function tables
SETUPS = {
    "STM32F405RGT6": {"PA9": ("USART1_TX", 7), "PA10": ("USART1_RX", 7), "PB6": ("I2C1_SCL", 4), "PB7": ("I2C1_SDA", 4), "PA5": ("SPI1_SCK", 5), "PC13": ("GPIO_Output", None)},
    "STM32F072CBT6": {"PA9": ("USART1_TX", 1), "PA10": ("USART1_RX", 1), "PB13": ("I2C2_SCL", 5), "PB14": ("I2C2_SDA", 5), "PA5": ("SPI1_SCK", 0), "PB0": ("GPIO_Input", None)},
}


def _registers(value: str) -> tuple[dict, dict, dict]:
    """(pin file's pins, the registers of a chip that is set up for them, the RCC's bits), encoded here from the manuals' register layout."""
    chip = chip_of([value])
    pins = {p: F._entry(p, f) for p, (f, _) in SETUPS[value].items()}
    regs, rcc = {}, {}

    def clock(unit):
        _, at, bit = clock_enables(chip.facts["series"])[unit]
        rcc[at] = rcc.get(at, 0) | 1 << bit
    for p, (f, af) in SETUPS[value].items():
        port, n = f"GPIO{p[1]}", int(p[2:])
        clock(port)
        for r in ("MODER", "AFRL", "AFRH"):
            regs.setdefault(f"{port}.{r}", 0)
        regs[f"{port}.MODER"] |= {"GPIO_Output": 1, "GPIO_Input": 0}.get(f, 2) << 2 * n
        if af is not None:
            regs[f"{port}.{'AFRL' if n < 8 else 'AFRH'}"] |= af << n % 8 * 4
            clock(f.split("_")[0])
    old = value.startswith("STM32F4")
    regs |= {"usart1.CR1": 1 << 13 if old else 1, "usart1.BRR": 139, "i2c1.CR1": int(old), "i2c2.CR1": int(not old), "spi1.CR1": 1 << 6, "timer3.CR1": 0}
    return pins, regs, rcc


def test_each_slip_is_told_and_a_right_setup_is_not():
    """One bit or number changed at a time in two families' registers. Catches: any of them let through or blamed on another pin, and a word
    about a chip that is set up as its pin file says."""
    def case(rng):
        value = rng.choice(sorted(SETUPS))
        return value, None, *_registers(value)

    def run(c):
        value, _, pins, regs, rcc = c
        hz = {"usart1": 16e6}
        errors, other, unchecked = U.judge(pins, chip_of([value]), regs, rcc, {"usart1"} if value.startswith("STM32F4") else set(), hz)
        assert not errors and not other and not unchecked, " | ".join(errors + other + unchecked)

    def slip(c):
        value, _, pins, regs, rcc = c
        kind = slips.pop() if slips else "clock"
        pin = "PA9"
        if kind == "clock":
            for at in rcc:
                rcc[at] &= ~(1 << clock_enables(chip_of([value]).facts["series"])["USART1"][2]) if at == clock_enables(chip_of([value]).facts["series"])["USART1"][1] else ~0
            return value, ("USART1", "never turned its clock on"), pins, regs, rcc
        if kind == "function":
            regs["GPIOA.AFRH"] ^= 3 << 4
            return value, (pin, "alternate function"), pins, regs, rcc
        if kind == "mode":
            regs["GPIOA.MODER"] &= ~(3 << 18)
            return value, (pin, "an input"), pins, regs, rcc
        if kind == "analog":
            regs["GPIOB.MODER"] |= 3 << 2 * (6 if value.startswith("STM32F4") else 13)
            return value, ("I2C", "analog"), pins, regs, rcc
        regs["usart1.BRR"] = 1 if kind == "no rate" else 100
        return value, ("USART1", "register is 1" if kind == "no rate" else "160000 baud"), pins, regs, rcc
    slips = ["clock", "function", "mode", "analog", "no rate", "odd rate"] * 5
    P.catches(run, case, break_it=slip, named=lambda c: c[1], seeds=range(30))


def test_a_program_that_ended_in_a_fault_or_without_a_handler_is_told(work):
    """An F0's Cortex-M0 has no fault registers: that it stands in HardFault is all it tells. Catches: a crashed program that looks like a quiet
    one; an interrupt that ends in the start-up code's endless loop, on any core; a word about one that sleeps in its main loop."""
    code = """extern int _estack; void Default_Handler(void) { for (;;) { } }
void Reset_Handler(void) { %s for (;;) { } }
__attribute__((section(".isr_vector"), used)) const void *vectors[48] = {&_estack, Reset_Handler, [2 ... 47] = Default_Handler};
"""
    gcc = shutil.which("arm-none-eabi-gcc")
    assert gcc, "arm-none-eabi-gcc is needed to build the test firmware"
    (work / "fw.ld").write_text(LD, encoding="utf-8")
    crash, stray = '__asm__("udf #0");', "*(volatile unsigned *)0xE000E100 = 1 << 5; *(volatile unsigned *)0xE000E200 = 1 << 5;"
    for value, core, what, said in (("STM32F072CBT6", "cortex-m0", crash, "HardFault"), ("STM32F072CBT6", "cortex-m0", stray, "interrupt 5"),
                                    ("STM32F405RGT6", "cortex-m4", stray, "interrupt 5"), ("STM32F072CBT6", "cortex-m0", "", None)):
        (work / "fw.c").write_text(code % what, encoding="utf-8")
        subprocess.run([gcc, f"-mcpu={core}", "-mthumb", "-Os", "-ffreestanding", "-nostdlib", "-T", str(work / "fw.ld"), str(work / "fw.c"), "-o", str(work / "fw.elf")],
                       check=True, capture_output=True)
        out = F.run_firmware(board(CHIPS[value][0], value, {"LED_R": "PB0"}), str(work / "fw.elf"), seconds=0.01, out_dir=str(work / "r"))
        assert [said in e for e in out["errors"]] == ([True] if said else []), (value, said, out["errors"])
