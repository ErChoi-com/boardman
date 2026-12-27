"""After a run on an STM32: did the firmware set the chip up so that it works outside the simulator too?

Renode's peripherals answer whether their clock is on or not, whatever a pin's mode and alternate function are, and at any baud rate.
So a program that forgets a clock enable, the commonest slip on these chips, runs clean there and is dead on the board. What the run left in the
registers is held against the pin file and ST's data: `probe` says what to look at, `judge` what it means.
"""
from __future__ import annotations

import re

from .fw_chips import Chip, clock_enables, rcc_address

V2 = {"MODER": 0x00, "AFRL": 0x20, "AFRH": 0x24}
F1 = {"CRL": 0x00, "CRH": 0x04}
MODES = {"in": "an input", "out": "an output", "af": "set to a peripheral", "analog": "analog"}
NO_READ_BACK = ("stm32f0", "stm32f1", "stm32h7")       # Renode's RCC of these gives the value after reset, whatever was written
H7_CORE_1 = (0x130, 0x190, 0x60)            # an H7's RCC has the same enables a second time, for the one core: from, to, how far up
LEAST_BRR = 16                              # by 16 fold oversampling (each manual, USART_BRR); by 8 fold it is 8
RATES = sorted({r * k for r in (300, 14400, 62500, 100000) for k in (1, 2, 4, 8, 16, 32, 64)} | {31250, 57600, 115200, 128000, 230400, 256000, 420000, 460800,
                                                                                                 500000, 921600, 1000000, 1500000, 2000000, 3000000, 4000000})
RATE_ERROR = 0.03                           # farther from every usual rate than this is worth a word
AF_FREE = {"SYS", "DEBUG", "RCC", "RTC", "PWR", "USB", "GPIO"}       # theirs whatever the pin's mode, or set in many ways


def probe(pins, chip: Chip | None, periph: dict) -> dict:
    """{name: address} of the registers to read when the run ends. pins: those to know the mode of; periph: bench.repl_info's."""
    if chip is None or chip.family != "stm32":
        return {}
    out = {}
    if chip.facts["series"] not in NO_READ_BACK:
        out |= {f"RCC.{reg}": rcc_address(chip.facts["series"]) + at for reg, at, _ in clock_enables(chip.facts["series"]).values()}
    layout = F1 if chip.facts["series"] == "stm32f1" else V2
    for port in sorted({p[1] for p in pins if re.fullmatch(r"P[A-K]\d+", p)}):
        if at := periph.get(f"gpioPort{port}"):
            out |= {f"GPIO{port}.{r}": at["addr"] + o for r, o in layout.items()}
    for name, d in periph.items():
        if re.fullmatch(r"(lp)?us?art\d+", name):
            old = d["type"] == "UART.STM32_UART"            # SR, DR, BRR, CR1: an F1's and F4's
            out |= {f"{name}.CR1": d["addr"] + (0x0C if old else 0), f"{name}.BRR": d["addr"] + (0x08 if old else 0x0C)}
        elif re.fullmatch(r"(i2c|spi|timer)\d+", name) and "STM32" in d["type"]:
            out[f"{name}.CR1"] = d["addr"]
    return out


def watch(chip: Chip | None) -> list[int]:
    """The addresses of the RCC's enable registers, which a program writes to turn clocks on."""
    if chip is None:
        return []
    series = chip.facts["series"]
    at = {rcc_address(series) + o for _, o, _ in clock_enables(series).values()}
    return sorted(at | ({a + H7_CORE_1[2] for a in at} if series == "stm32h7" else set()))


def _on(name: str, cr1: int, series: str, old_uart: bool) -> bool:
    """Whether the peripheral's own enable bit is set."""
    kind = re.sub(r"\d+$", "", name)
    bit = {"i2c": 0, "timer": 0, "spi": 0 if series == "stm32h7" else 6}.get(kind, 13 if old_uart else 0)
    return bool(cr1 >> bit & 1)


def mode(series: str, regs: dict, pin: str) -> tuple[str, int | None]:
    """(in, out, af or analog, the alternate function's number) of a pin."""
    port, n = f"GPIO{pin[1]}", int(pin[2:])
    if series == "stm32f1":
        c = regs[f"{port}.{'CRL' if n < 8 else 'CRH'}"] >> n % 8 * 4 & 15
        return ("analog" if c == 0 else "in") if not c & 3 else "af" if c & 8 else "out", None
    of = ("in", "out", "af", "analog")[regs[f"{port}.MODER"] >> 2 * n & 3]
    return of, regs[f"{port}.{'AFRL' if n < 8 else 'AFRH'}"] >> n % 8 * 4 & 15 if of == "af" else None


def _wanted(d: dict, f1: bool) -> str | None:
    """The mode a pin of the pin file has to have; None where that isn't fixed."""
    f = d["function"].upper()
    if d["dir"] in ("in", "out", "analog"):
        return d["dir"]
    unit, _, line = f.partition("_")
    unit = re.sub(r"\d+$", "", unit)
    if unit in AF_FREE:
        return None
    if unit in ("ADC", "DAC"):
        return "analog"
    if f1 and line in ("RX", "MISO"):
        return "in"
    return "af" if d["role"] or unit == "TIM" and re.match(r"CH\d", line) else None


def judge(pins: dict, chip: Chip, regs: dict, switched_on: dict[int, int], old_uarts: set, apb_hz: dict[str, float] | None) -> tuple[list, list]:
    """(errors, pins that ended otherwise than the pin file says).

    regs: probe()'s names with the values at the end; switched_on: offset in the RCC -> every bit that was ever written 1 there;
    old_uarts: those with an F1's registers; apb_hz: {peripheral: the clock of its APB}, where that is known."""
    series, errors, other = chip.facts["series"], [], []
    f1 = series == "stm32f1"
    enables = clock_enables(series)
    if series == "stm32h7":
        lo, hi, up = H7_CORE_1
        switched_on = {**switched_on, **{o - up: v | switched_on.get(o - up, 0) for o, v in switched_on.items() if lo <= o < hi}}

    def dead(unit: str) -> str | None:
        """The enable bit that was never set, or None. One that was, and isn't any more, goes to `other`: the program may be asleep."""
        reg, at, bit = enables.get(unit, (None, 0, 0))
        if not reg:
            return None
        named = f"RCC {reg}, {'IOP' + unit[4:] if f1 and unit.startswith('GPIO') else unit}EN"
        if not switched_on.get(at, 0) >> bit & 1:
            return named
        if not regs.get(f"RCC.{reg}", ~0) >> bit & 1:
            other.append(f"{unit}: in use, and the run ended with its clock off ({named})")
        return None

    running = {}
    for name in sorted(r.removesuffix(".CR1") for r in regs if r.endswith(".CR1")):
        unit = name.upper().replace("TIMER", "TIM")
        running[unit] = _on(name, regs[f"{name}.CR1"], series, name in old_uarts)
        if not running[unit]:
            continue
        if bit := dead(unit):
            errors.append(f"{unit}: the firmware uses it and never turned its clock on ({bit}): on the chip it stays dead, the simulator doesn't mind")
        brr = regs.get(f"{name}.BRR")
        if brr is None or unit.startswith("LP"):
            continue
        by8 = bool(regs[f"{name}.CR1"] >> 15 & 1)
        if brr < (LEAST_BRR if not by8 else LEAST_BRR // 2):
            errors.append(f"{unit}: its baud rate register is {brr}, and the least that works is {LEAST_BRR if not by8 else LEAST_BRR // 2}: no baud rate comes out, the simulator doesn't mind")
        elif not by8 and apb_hz and (hz := apb_hz.get(name)):
            baud = hz / brr
            near = min(RATES, key=lambda r: abs(baud / r - 1))
            if abs(baud / near - 1) > RATE_ERROR:
                other.append(f"{unit}: BRR {brr} makes {baud:.0f} baud from {hz / 1e6:g} MHz, which is no usual rate (unless it was given another clock than its APB's)")
    reached = {}
    for pin, d in sorted(pins.items()):
        port = f"GPIO{pin[1]}"
        if f"{port}.{'CRL' if f1 else 'MODER'}" not in regs or (want := _wanted(d, f1)) is None:
            continue
        was, af = mode(series, regs, pin)
        if was != want:
            unit = d["role"] and d["role"][0]
            what = f"{pin} ({d['function']}): the run left it {MODES[was]}, not {MODES[want]}"
            if unit and running.get(unit) and not (want == "in" and was == "af"):
                errors.append(f"{what}, with {unit} switched on: on the chip that line is dead, the simulator doesn't mind")
            else:
                other.append(what)
            continue
        if want in ("out", "af"):
            reached[port] = pin
        how = next((h for u, ln, h in chip.functions(pin) if d["role"] == (u, ln)), None)
        if af is not None and isinstance(how, int) and af != how:
            errors.append(f"{pin}: set to alternate function {af}, and {d['function']} is {how} there: on the chip that line is dead, the simulator doesn't mind")
    errors += [f"{port}: the firmware sets {pin} up and never turned the port's clock on ({bit}): on the chip its pins do nothing, the simulator doesn't mind"
               for port, pin in sorted(reached.items()) if (bit := dead(port))]
    return errors, other
