"""The clocks of an STM32's timers, from its core clock and the APB prescalers that the firmware's pin file gives.

A timer counts at its APB's clock, or at twice that when the APB is divided at all (the clock tree in each reference manual's RCC
chapter: "if the APB prescaler is 1, x1, else x2"). Renode's chip files give every timer one fixed rate instead, mostly 10 MHz.
"""
from __future__ import annotations

import re
from itertools import product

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


# where each family keeps its clock's settings (offsets in the RCC; the chapter RCC of RM0091, RM0090, RM0385, RM0376), and its internal oscillator's Hz.
# Of an F0's, Renode gives back CFGR's SW alone: the rest is taken from what the program wrote.
SETTINGS = {"stm32f0": ({"CFGR": 0x04}, 8e6), "stm32f4": ({"PLLCFGR": 0x04, "CFGR": 0x08}, 16e6), "stm32f7": ({"PLLCFGR": 0x04, "CFGR": 0x08}, 16e6),
            "stm32l0": ({"CR": 0x00, "ICSCR": 0x04, "CFGR": 0x0C}, 16e6)}
WRITTEN = {"stm32f0": (0x00, 0x04, 0x2C)}   # CR, CFGR, CFGR2
HSE_PINS = {"stm32f0": ("PF0", "PF1"), "stm32f4": ("PH0", "PH1"), "stm32f7": ("PH0", "PH1"), "stm32l0": ("PH0", "PH1")}


PLLON = 1 << 24        # in the RCC's CR


def core_clocks(series: str, regs: dict[str, int], wrote: list[tuple[int, int]], hse: float | None) -> list[tuple[float | None, str]] | None:
    """[(Hz of the core as the registers leave it, where from)]; no Hz: it comes from a crystal or clock at OSC_IN whose frequency isn't known. None for
    a chip whose RCC can't be read back. regs: SETTINGS' names; wrote: (offset, value) of the program's writes to the RCC, in order.
    Of an F0's CFGR Renode gives back only which clock is in use. Another field has the value last written to it; where that is 0, the program may as well
    have read the register, got 0 from Renode and written it back: then the value before counts too. The PLL's fields can't change while it is on (RM0091 6.4.2)."""
    if series not in SETTINGS:
        return None
    hsi, cfgr = SETTINGS[series][1], regs["CFGR"]
    source = cfgr & 3
    if series == "stm32f0":
        def field(at: int, low: int, mask: int, of_pll: bool = True) -> list[int]:
            now, before, on = 0, 0, False
            for offset, value in wrote:
                on = bool(value & PLLON) if offset == 0 else on
                if offset == at and not (of_pll and on):
                    now = value >> low & mask
                    before = now or before
            return [now] if now == before else [before, now]
        out = []
        for hpre, src, mul, div, half in product(field(4, 4, 15, False), field(4, 15, 3), field(4, 18, 15), field(0x2C, 0, 15), field(4, 17, 1)):
            prediv, by = (div | half) + 1, min(mul + 2, 16)
            feed = ((hsi, 1 / 2, "HSI"), (hsi, 1 / prediv, "HSI"), (hse, 1 / prediv, "HSE"), (48e6, 1 / prediv, "HSI48"))[src]
            of = ((hsi, 1, "HSI"), (hse, 1, "HSE"), (feed[0], feed[1] * by, f"PLL from {feed[2]}"), (48e6, 1, "HSI48"))[source]
            out.append((of[0] * of[1] / _divided(hpre) if of[0] else None, of[2]))
        return list(dict.fromkeys(out))
    if series == "stm32l0":
        hsi /= 4 if regs["CR"] & 8 else 1
        msi = 65536 * 2 ** min(regs["ICSCR"] >> 13 & 7, 6)
        times, div = (3, 4, 6, 8, 12, 16, 24, 32, 48)[min(cfgr >> 18 & 15, 8)], (cfgr >> 22 & 3) + 1
        of = ((msi, 1, "MSI"), (hsi, 1, "HSI16"), (hse, 1, "HSE"), (hse if cfgr >> 16 & 1 else hsi, times / div, f"PLL from {'HSE' if cfgr >> 16 & 1 else 'HSI16'}"))[source]
    else:
        pll = regs["PLLCFGR"]
        out = max(pll >> 28 & 7, 2) if source == 3 else 2 * (pll >> 16 & 3) + 2       # SW 3: the PLL's R output, on the lines that have one
        feed, name = (hse, "HSE") if pll >> 22 & 1 else (hsi, "HSI")
        of = ((hsi, 1, "HSI"), (hse, 1, "HSE"), *[(feed, (pll >> 6 & 511) / max(pll & 63, 1) / out, f"PLL from {name}")] * 2)[source]
    return [(of[0] * of[1] / _divided(cfgr >> 4 & 15) if of[0] else None, of[2])]


def _divided(hpre: int) -> int:
    """The AHB prescaler by its code: there is no 32."""
    return 1 if hpre < 8 else (2, 4, 8, 16, 64, 128, 256, 512)[hpre - 8]


def disagrees(fw: dict, part: str, clocks: list[tuple[float | None, str]] | None) -> tuple[str | None, str | None]:
    """(error, what isn't checked) of the clock that the program set (core_clocks) against the pin file's, by which the simulation ran."""
    said = fw.get("sysclk_hz")
    if not said or not clocks or any(hz and abs(hz - said) <= 0.005 * said for hz, _ in clocks):
        return None, None
    hz, of = next((c for c in clocks if c[0] is None), clocks[0])
    if hz is None:
        return None, f"clock: the firmware runs the {part} from its {of}, whose frequency the board doesn't tell, so the pin file's {said / 1e6:g} MHz isn't checked"
    why = (f"clock: the firmware leaves the {part}'s core at {hz / 1e6:.4g} MHz ({of}), and its pin file says sysclk_hz {said / 1e6:g} MHz: "
           f"SysTick, timers and baud rates were simulated by the pin file, and are {hz / said:.3g} times as fast on the board")
    return (None, why) if of in ("HSI", "MSI") else (why, None)     # left on the clock it starts with: a test program may mean to
