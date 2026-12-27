"""The clocks of an STM32's timers, from its core clock and the APB prescalers that the firmware's pin file gives.

A timer counts at its APB's clock, or at twice that when the APB is divided at all (the clock tree in each reference manual's RCC
chapter: "if the APB prescaler is 1, x1, else x2"). Renode's chip files give every timer one fixed rate instead, mostly 10 MHz.
"""
from __future__ import annotations

import re

# the most the AHB, APB1 and APB2 take, in MHz (each datasheet's "General operating conditions": fHCLK, fPCLK1, fPCLK2)
LIMITS = [
    (r"^STM32F0", 48, 48, 48), (r"^STM32F10[0-3]", 72, 36, 72), (r"^STM32F401", 84, 42, 84), (r"^STM32F41[0-2]", 100, 50, 100),
    (r"^STM32F4[0-1]", 168, 42, 84), (r"^STM32F4", 180, 45, 90), (r"^STM32F7", 216, 54, 108), (r"^STM32H7", 240, 120, 120), (r"^STM32L0", 32, 32, 32),
]
CORE_ABOVE_AHB = r"^STM32H7"        # its core may run at twice the AHB's most; elsewhere the core's clock is the AHB's
ONE_APB = r"^STM32F0"               # one prescaler for all of its timers
APB2_FROM = 0x40010000              # APB1's peripherals are below it, APB2's from it on, on all of these (the memory maps)
APB_PRESCALERS = (1, 2, 4, 8, 16)
KEYS = {"apb1_prescaler", "apb2_prescaler", "apb1_timer_hz", "apb2_timer_hz"}       # of a pin file; sysclk_hz beside them


def timer_clock(core_hz: float, apb: int) -> float:
    """Hz of the timers behind an APB prescaler."""
    return core_hz / apb * (1 if apb == 1 else 2)


def of_timers(fw: dict, part: str, core_hz: float, timers: dict[str, int]) -> tuple[dict[str, int], list[str]]:
    """({timer: Hz}, what had to be assumed) for {timer: address}. fw: the pin file, as firmware.read_firmware gives it."""
    row = next((r for r in LIMITS if re.match(r[0], part, re.I)), None)
    if row is None:
        return {}, [f"timers: which clock they have on a {part} is not known here, so they run at the rate of Renode's file for it"]
    halved = re.match(CORE_ABOVE_AHB, part, re.I) and core_hz > row[1] * 1e6
    hclk, hz, said = core_hz / 2 if halved else core_hz, {}, []
    for n in (1, 2):
        gives = 1 if n == 2 and re.match(ONE_APB, part, re.I) else n
        if own := fw.get(f"apb{gives}_timer_hz"):
            hz[n] = own
            continue
        apb = fw.get(f"apb{gives}_prescaler")
        if not apb:
            apb = next((a for a in APB_PRESCALERS if hclk / a <= row[1 + n] * 1e6), APB_PRESCALERS[-1])
            if apb > 1:
                said.append(f"APB{n} divided by {apb}, the least that keeps it within its {row[1 + n]} MHz: timers there at {timer_clock(hclk, apb) / 1e6:g} MHz")
        hz[n] = timer_clock(hclk, apb)
    if said:
        if halved:
            said.insert(0, "the AHB at half the core's clock, which it needs")
        said = [f"timers: the pin file doesn't say how the clock reaches them (apb1_prescaler, apb2_prescaler, or apb1_timer_hz, apb2_timer_hz). Taken: {'; '.join(said)}"]
    return {t: round(hz[1 if at < APB2_FROM else 2]) for t, at in timers.items()}, said


def apb_clocks(fw: dict, part: str) -> dict[int, float] | None:
    """{1: APB1's Hz, 2: APB2's}, or None where the pin file and the chip's limits leave them open."""
    row, core = next((r for r in LIMITS if re.match(r[0], part, re.I)), None), fw.get("sysclk_hz")
    if not row or not core or re.match(CORE_ABOVE_AHB, part, re.I):
        return None
    of = {n: fw.get("apb1_prescaler" if re.match(ONE_APB, part, re.I) else f"apb{n}_prescaler") for n in (1, 2)}
    if any(not of[n] and core > row[1 + n] * 1e6 for n in of):
        return None
    return {n: core / (of[n] or 1) for n in of}


def over(fw: dict, part: str) -> list[tuple[int, float, float]]:
    """[(APB, its Hz, the most it takes)] for each prescaler of the pin file that leaves its APB too fast."""
    row = next((r for r in LIMITS if re.match(r[0], part, re.I)), None)
    core = fw.get("sysclk_hz")
    if not row or not core:
        return []
    hclk = core / 2 if re.match(CORE_ABOVE_AHB, part, re.I) and core > row[1] * 1e6 else core
    return [(n, hclk / apb, row[1 + n] * 1e6) for n in (1, 2) if (apb := fw.get(f"apb{n}_prescaler")) and hclk / apb > row[1 + n] * 1.001e6]
