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


def of_timers(fw: dict, part: str, core_hz: float, timers: dict[str, int]) -> tuple[dict[str, int], list[str]]:
    """({timer: Hz}, what had to be assumed) for {timer: address}. fw: the pin file, as firmware.read_firmware gives it."""
    row = limits(part)
    if row is None:
        return {}, [f"timers: which clock they have on a {part} is not known here, so they run at the rate of Renode's file for it"]
    halved = re.match(CORE_ABOVE_AHB, part, re.I) and core_hz > row[0] * 1e6
    hclk, hz, said = core_hz / 2 if halved else core_hz, {}, []
    for n in (1, 2):
        gives = 1 if n == 2 and re.match(ONE_APB, part, re.I) else n
        if own := fw.get(f"apb{gives}_timer_hz"):
            hz[n] = own
            continue
        apb = fw.get(f"apb{gives}_prescaler")
        if not apb:
            apb = next((a for a in APB_PRESCALERS if hclk / a <= row[n] * 1e6), APB_PRESCALERS[-1])
            if apb > 1:
                said.append(f"APB{n} divided by {apb}, the least that keeps it within its {row[n]} MHz: timers there at {timer_clock(hclk, apb) / 1e6:g} MHz")
        hz[n] = timer_clock(hclk, apb)
    if said:
        if halved:
            said.insert(0, "the AHB at half the core's clock, which it needs")
        said = [f"timers: the pin file doesn't say how the clock reaches them (apb1_prescaler, apb2_prescaler, or apb1_timer_hz, apb2_timer_hz). Taken: {'; '.join(said)}"]
    return {t: round(hz[1 if at < APB2_FROM else 2]) for t, at in timers.items()}, said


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
