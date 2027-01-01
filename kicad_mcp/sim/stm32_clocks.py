"""The clocks of an STM32's timers, from its core clock and the APB prescalers that the firmware's pin file gives.

A timer counts at its APB's clock, or at twice that when the APB is divided at all (the clock tree in each reference manual's RCC
chapter: "if the APB prescaler is 1, x1, else x2"). Renode's chip files give every timer one fixed rate instead, mostly 10 MHz.
"""
from __future__ import annotations

import re

# the most the AHB, APB1 and APB2 take, in MHz, and the lines of chips that it holds for. By each line's own name, never "the F4 that is left over": a
# neighbour's row fails right firmware. Source: ST's datasheets, table "General operating conditions", fHCLK, fPCLK1, fPCLK2 (fetched from st.com on
# 28 Dec 2026: F100, F101, F102, F105, F401, F410, F412, F413, F423, F427, F446, F723, F750, H723, H730, H7R3; H7A3's from its block diagram)
_ROWS = [
    ((48, 48, 48), "F030 F031 F038 F042 F048 F051 F058 F070 F071 F072 F078 F091 F098"),
    ((24, 24, 24), "F100"), ((36, 36, 36), "F101"), ((48, 24, 48), "F102"), ((72, 36, 72), "F103 F105 F107"),
    ((84, 42, 84), "F401"), ((168, 42, 84), "F405 F407 F415 F417"), ((100, 50, 100), "F410 F411 F412 F413 F423"),
    ((180, 45, 90), "F427 F429 F437 F439 F446 F469 F479"),
    ((216, 54, 108), "F722 F723 F730 F732 F733 F745 F746 F750 F756 F765 F767 F768 F769 F777 F778 F779"),
    ((275, 137.5, 137.5), "H723 H725 H730 H733 H735"), ((240, 120, 120), "H742 H743 H745 H747 H750 H753 H755 H757"),
    ((280, 140, 140), "H7A3 H7B0 H7B3"), ((300, 150, 150), "H7R3 H7R7 H7S3 H7S7"),
    ((32, 32, 32), "L010 L011 L021 L031 L041 L051 L052 L053 L062 L063 L071 L072 L073 L081 L082 L083"),
]
LIMITS = {line: most for most, lines in _ROWS for line in lines.split()}
CORE_ABOVE_AHB = r"^STM32H7"        # its core may run at twice the AHB's most; elsewhere the core's clock is the AHB's
ONE_APB = r"^STM32F0"               # one prescaler for all of its timers
APB2_FROM = 0x40010000              # APB1's peripherals are below it, APB2's from it on, on all of these (the memory maps)
APB_PRESCALERS = (1, 2, 4, 8, 16)
KEYS = {"apb1_prescaler", "apb2_prescaler", "apb1_timer_hz", "apb2_timer_hz"}       # of a pin file; sysclk_hz beside them


def limits(part: str) -> tuple[float, float, float] | None:
    """(AHB, APB1, APB2) in MHz that this chip takes at most; None: its line has no row here, so nothing of it is judged."""
    m = re.match(r"STM32(\w{4})", part, re.I)
    return LIMITS.get(m[1].upper()) if m else None


def timer_clock(core_hz: float, apb: int) -> float:
    """Hz of the timers behind an APB prescaler."""
    return core_hz / apb * (1 if apb == 1 else 2)


def of_timers(fw: dict, part: str) -> dict[int, int]:
    """{1: Hz of the timers on APB1, 2: on APB2} by the pin file fw (firmware.read_firmware), which has the core's clock; a prescaler that it
    doesn't give is the least that keeps the bus within its limit. Empty where the chip's limits aren't known here."""
    row, core_hz = limits(part), fw["sysclk_hz"]
    if row is None:
        return {}
    hclk, hz = core_hz / 2 if re.match(CORE_ABOVE_AHB, part, re.I) and core_hz > row[0] * 1e6 else core_hz, {}
    for n in (1, 2):
        gives = 1 if n == 2 and re.match(ONE_APB, part, re.I) else n
        apb = fw.get(f"apb{gives}_prescaler") or next((a for a in APB_PRESCALERS if hclk / a <= row[n] * 1e6), APB_PRESCALERS[-1])
        hz[n] = round(fw.get(f"apb{gives}_timer_hz") or timer_clock(hclk, apb))
    return hz


def apb_clocks(fw: dict, part: str) -> dict[int, float] | None:
    """{1: APB1's Hz, 2: APB2's}, or None where the pin file and the chip's limits leave them open."""
    row, core = limits(part), fw.get("sysclk_hz")
    if not row or not core or re.match(CORE_ABOVE_AHB, part, re.I):
        return None
    of = {n: fw.get("apb1_prescaler" if re.match(ONE_APB, part, re.I) else f"apb{n}_prescaler") for n in (1, 2)}
    if any(not of[n] and core > row[n] * 1e6 for n in of):
        return None
    return {n: core / (of[n] or 1) for n in of}


def over(fw: dict, part: str) -> list[tuple[int, float, float]]:
    """[(APB, its Hz, the most it takes)] for each prescaler of the pin file that leaves its APB too fast."""
    row = limits(part)
    core = fw.get("sysclk_hz")
    if not row or not core:
        return []
    hclk = core / 2 if re.match(CORE_ABOVE_AHB, part, re.I) and core > row[0] * 1e6 else core
    return [(n, hclk / apb, row[n] * 1e6) for n in (1, 2) if (apb := fw.get(f"apb{n}_prescaler")) and hclk / apb > row[n] * 1.001e6]


# where a crystal or an outside clock is fitted
HSE_PINS = {"stm32f0": ("PF0", "PF1"), "stm32f1": ("PD0", "PD1", "OSC_IN", "OSC_OUT"), "stm32h7": ("PH0", "PH1"), "stm32f4": ("PH0", "PH1"), "stm32f7": ("PH0", "PH1"), "stm32l0": ("PH0", "PH1")}


def disagrees(fw: dict, part: str, told: str | None) -> tuple[str | None, str | None]:
    """(error, what isn't checked) of the clock that the program set against the pin file's. told: BoardmanClocks.cs's Told at the end of a run,
    "Hz of the core;where it comes from;Hz simulated", 0 Hz where that is a crystal or clock whose frequency isn't known."""
    if not told:
        return None, None
    said = fw.get("sysclk_hz")
    hz, of, taken = told.split(";")
    hz = int(hz)
    if not said:
        return None, None if hz else (f"clock: the firmware runs the {part} from its {of}, whose frequency neither the board nor the pin file (sysclk_hz) tells. "
                                      f"Simulated with the core at {int(taken) / 1e6:g} MHz: SysTick, timers and baud rates are off by what the crystal differs from the usual one")
    if not hz:
        return None, f"clock: the firmware runs the {part} from its {of}, whose frequency the board doesn't tell, so the pin file's {said / 1e6:g} MHz isn't checked"
    if abs(hz - said) <= 0.005 * said:
        return None, None
    why = f"clock: the firmware leaves the {part}'s core at {hz / 1e6:.4g} MHz ({of}), and its pin file says sysclk_hz {said / 1e6:g} MHz"
    if of in ("HSI", "HSI16", "MSI"):           # left on the clock it starts with: a test program may mean to
        return None, f"{why}: SysTick and timers were simulated by the pin file, and are {hz / said:.3g} times as fast on the board"
    return f"{why}: SysTick and timers were simulated as the firmware sets them, and what was worked out from the pin file (baud rates, limits) is off", None
