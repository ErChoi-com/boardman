"""An STM32's timers count at the clock its firmware gives them: the APB's, or twice that when the APB is divided.

Renode's chip files run every timer at 10 MHz whatever the chip's clock: a 1 kHz PWM came out at 208 Hz on an F072 at 48 MHz, next to a
SysTick that was right, and nothing said so. The firmware here is bare register writes, with addresses, interrupt numbers and enable
bits from the reference manuals (memory map, vector table, RCC), so nothing of boardman's is on the reference side.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from kicad_mcp.kicad.paths import SYMBOL_DIR
from kicad_mcp.sim import bench as B, firmware as F, fw_pin_rules as R, stm32_clocks as K
from kicad_mcp.sim.cosim import Cosim
from fw_boards import board
from quality import properties as P

# value: symbol, core, clock settings, Hz of the timers on APB1 and on APB2 by the reference manual's clock tree
CHIPS = {
    "STM32F072CBT6": ("MCU_ST_STM32F0:STM32F072CBTx", "cortex-m0", {"sysclk_hz": 48_000_000}, 48e6, 48e6),
    "STM32F103C8T6": ("MCU_ST_STM32F1:STM32F103C8Tx", "cortex-m3", {"sysclk_hz": 72_000_000, "apb1_prescaler": 2, "apb2_prescaler": 1}, 72e6, 72e6),
    "STM32F405RGT6": ("MCU_ST_STM32F4:STM32F405RGTx", "cortex-m4", {"sysclk_hz": 168_000_000, "apb1_prescaler": 4, "apb2_prescaler": 2}, 84e6, 168e6),
    "STM32F746VGT6": ("MCU_ST_STM32F7:STM32F746VGTx", "cortex-m7", {"sysclk_hz": 16_000_000}, 16e6, 16e6),
    # Renode follows an H7's own clock registers: here its HSI at 64 MHz, D2PPRE1 = 2 and D2PPRE2 = 4, whatever the pin file says
    "STM32H753VIT6": ("MCU_ST_STM32H7:STM32H753VITx", "cortex-m7", {"sysclk_hz": 64_000_000}, 64e6, 32e6),
    "STM32L072CBT6": ("MCU_ST_STM32L0:STM32L072CBTx", "cortex-m0plus", {"sysclk_hz": 32_000_000, "apb1_prescaler": 8, "apb2_prescaler": 1}, 8e6, 32e6),
}
# family: GPIOA, GPIOB, their clocks (register, bits), APB1ENR, APB2ENR and the bit of the timer there, that timer, its interrupt, TIM2's
MAP = {
    "F0": (0x48000000, 0x48000400, 0x40021014, 3 << 17, 0x4002101C, 0x40021018, 11, 0x40012C00, 13, 15),
    "F1": (0x40010800, 0x40010C00, 0x40021018, 3 << 2, 0x4002101C, 0x40021018, 11, 0x40012C00, 25, 28),
    "F4": (0x40020000, 0x40020400, 0x40023830, 3, 0x40023840, 0x40023844, 0, 0x40010000, 25, 28),
    "F7": (0x40020000, 0x40020400, 0x40023830, 3, 0x40023840, 0x40023844, 0, 0x40010000, 25, 28),
    "H7": (0x58020000, 0x58020400, 0x580244E0, 3, 0x580244E8, 0x580244F0, 0, 0x40010000, 25, 28),
    "L0": (0x50000000, 0x50000400, 0x4002102C, 3, 0x40021038, 0x40021034, 2, 0x40010800, 20, 15),
}
COUNTS = {"D1": (99, 999), "D2": (79, 1249), "D3": (49, 2999)}         # PSC and ARR: TIM3's PWM, TIM2's interrupt, TIM1's (an L0: TIM21's)
C = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(uintptr_t)(a))
extern uint32_t _estack;
static void out(uint32_t port, int n)
{
#ifdef OLD_GPIO
    R(port + n / 8 * 4) = (R(port + n / 8 * 4) & ~(15u << n % 8 * 4)) | 1u << n % 8 * 4;
#else
    R(port) = (R(port) & ~(3u << 2 * n)) | 1u << 2 * n;
#endif
}
static void tick(uint32_t t, uint32_t psc, uint32_t arr) { R(t + 0x28) = psc; R(t + 0x2C) = arr; R(t + 0x14) = 1; R(t + 0x10) = 0; R(t + 0x0C) = 1; R(t) = 1; }
static uint32_t a, b;
void Irq(void)
{
    if (R(0x40000010) & 1) { R(0x40000010) = 0; b ^= 1; R(GPIOB + BSRR) = b ? 2 : 2u << 16; }
    if (R(TIMX + 0x10) & 1) { R(TIMX + 0x10) = 0; a ^= 1; R(GPIOA + BSRR) = a ? 256 : 256u << 16; }
}
void Reset_Handler(void)
{
#ifdef H7
    R(0x5802441C) = 4 << 4 | 5 << 8;
#ifdef HSE
    R(0x58024400) |= 1 << 16; while (!(R(0x58024400) & 1 << 17)) { } R(0x58024410) = 2;
#endif
#endif
#ifdef PLL_F0
    R(0x40021004) = 10 << 18; R(0x40021000) |= 1 << 24; while (!(R(0x40021000) & 1 << 25)) { } R(0x40021004) |= 2;   /* HSI / 2 x 12 */
#endif
#ifdef PLL_F4
    R(0x40023804) = 16 | 336 << 6 | 1 << 16 | 7 << 24; R(0x40023800) |= 1 << 24; while (!(R(0x40023800) & 1 << 25)) { }     /* HSI / 16 x 336 / 4 */
    R(0x40023808) = 4 << 10; R(0x40023808) |= 2;
#endif
#ifndef FORGET
    R(GPIOEN) |= GPIOBITS; R(APB1ENR) |= 3;
#endif
    R(APB2ENR) |= 1u << TIMXBIT;
    out(GPIOB, 1); out(GPIOA, 8);
#ifdef OLD_GPIO
    R(GPIOB) = (R(GPIOB) & ~15u) | 9;
#else
    R(GPIOB + 0x20) = (R(GPIOB + 0x20) & ~15u) | AF; R(GPIOB) = (R(GPIOB) & ~3u) | 2;
#endif
    R(0x40000428) = PSC3; R(0x4000042C) = ARR3; R(0x4000043C) = (ARR3 + 1) / 4; R(0x4000041C) = 6 << 4; R(0x40000420) = 1 << 8; R(0x40000414) = 1; R(0x40000400) = 1;
    tick(0x40000000, PSC2, ARR2); tick(TIMX, PSC1, ARR1);
    R(0xE000E100) = 1u << TIM2IRQ | 1u << TIMXIRQ;
    for (;;) __asm__("wfi");
}
__attribute__((section(".isr_vector"), used)) const void *vectors[48] = {&_estack, Reset_Handler, [16 + TIM2IRQ] = Irq, [16 + TIMXIRQ] = Irq};
"""
IDLE = """extern int _estack; void Reset_Handler(void) { for (;;) { } }
__attribute__((section(".isr_vector"), used)) const void *vectors[2] = {&_estack, Reset_Handler};
"""
LD = """MEMORY { FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 16K RAM (rwx) : ORIGIN = 0x20000000, LENGTH = 6K }
_estack = 0x20001800; SECTIONS { .text : { KEEP(*(.isr_vector)) *(.text*) *(.rodata*) } > FLASH .bss (NOLOAD) : { *(.bss*) } > RAM }
"""


def _made(work, chip: str, crystal: str = "", *flags: str) -> tuple[str, str, str]:
    """(schematic, pin file, ELF): the PWM lights D1, each timer's interrupt toggles an LED."""
    lib, core, clock, *_ = CHIPS[chip]
    sch = board(lib, chip, {"LED_R": "PB0", "PLUS1": "PB1", "PLUS2": "PA8", **({"XI": "PH0", "XO": "PH1"} if crystal else {})},
                {"D2x": ("Device:LED", "red"), "D3x": ("Device:LED", "red"), **({"Y1": ("Device:Crystal", crystal)} if crystal else {})},
                {"PLUS1": "D2x.2", "PLUS2": "D3x.2", "GND": "D2x.1 D3x.1", **({"XI": "Y1.1", "XO": "Y1.2"} if crystal else {})})
    pins = work / f"{chip}.json"
    pins.write_text(json.dumps({"mcu": chip, **clock, "pins": {"PB0": {"function": "TIM3_CH3"}, "PB1": {"function": "GPIO_Output"},
                                                              "PA8": {"function": "GPIO_Output"}}}), encoding="utf-8")
    names = ("GPIOA", "GPIOB", "GPIOEN", "GPIOBITS", "APB1ENR", "APB2ENR", "TIMXBIT", "TIMX", "TIMXIRQ", "TIM2IRQ")
    family = chip[5:7]
    has = {**{n: f"{v:#x}" if v > 99 else v for n, v in zip(names, MAP[family])}, "BSRR": 16 if family == "F1" else 24, "AF": {"F0": 1}.get(family, 2),
           **{f"{r}{t}": v for t, led in ((3, "D1"), (2, "D2"), (1, "D3")) for r, v in zip(("PSC", "ARR"), COUNTS[led])}}
    gcc = shutil.which("arm-none-eabi-gcc")
    assert gcc, "arm-none-eabi-gcc is needed to build the test firmware"
    (work / "fw.c").write_text(C, encoding="utf-8")
    (work / "fw.ld").write_text(LD, encoding="utf-8")
    elf = work / f"{chip}.elf"
    subprocess.run([gcc, f"-mcpu={core}", "-mthumb", "-Os", "-ffreestanding", "-nostdlib", *(f"-D{k}={v}" for k, v in has.items()),
                    *{"F1": ["-DOLD_GPIO"], "H7": ["-DH7"] + ["-DHSE"] * bool(crystal)}.get(family, []), *flags, "-T", str(work / "fw.ld"), str(work / "fw.c"), "-o", str(elf)], check=True, capture_output=True)
    return sch, str(pins), str(elf)


def _period(changes: list, led: str) -> float:
    """Seconds between two times that this LED comes on."""
    on = [x["t"] for x in changes if x["led"] == led and x["on"]][1:]
    assert len(on) > 3, (led, changes[:5])
    return (on[-1] - on[0]) / (len(on) - 1)


def _expected(chip: str) -> dict:
    """(PSC + 1)(ARR + 1) / f; an LED that an interrupt toggles comes on every second time."""
    _, _, _, apb1, apb2 = CHIPS[chip]
    cycles = {led: (psc + 1) * (arr + 1) for led, (psc, arr) in COUNTS.items()}
    return {"D1": cycles["D1"] / apb1, "D2x": 2 * cycles["D2"] / apb1, "D3x": 2 * cycles["D3"] / apb2}


@pytest.mark.parametrize("chip", CHIPS)
def test_timers_keep_the_time_the_registers_say(work, chip):
    """A PWM and two timers' interrupts in run_firmware, on six families. Catches: Renode's 10 MHz left in, the x2 of a divided APB
    forgotten, APB1's clock given to a timer on APB2, one timer of the file left out."""
    sch, pins, elf = _made(work, chip)
    out = F.run_firmware(sch, elf, pins, seconds=0.12, out_dir=str(work / "r"))
    assert out["errors"] == [] and not [n for n in out["not_modelled"] if n.startswith("timers")], out
    for led, seconds in _expected(chip).items():
        assert _period(out["leds"], led) == pytest.approx(seconds, rel=0.002), (chip, led)


def test_an_h7_runs_from_the_crystal_that_is_fitted(work):
    """Renode follows the H7's clock registers, from a crystal that it takes to be 8 MHz. Catches: a board's 25 MHz crystal left at that."""
    sch, pins, elf = _made(work, "STM32H753VIT6", "25MHz")
    out = F.run_firmware(sch, elf, pins, seconds=0.1, out_dir=str(work / "r"))
    assert out["errors"] == [] and _period(out["leds"], "D1") == pytest.approx(100_000 / 25e6, rel=0.002), out["errors"]


def test_the_bench_and_the_cosimulation_have_the_same_clocks(work):
    """Catches: the clocks set for run_firmware alone, or a PWM's frequency in the circuit worked out from SysTick's clock."""
    chip = "STM32F405RGT6"
    sch, pins, elf = _made(work, chip)
    b = B.make_bench(sch, elf, pins)
    try:
        b.run(0.04)
        want = _expected(chip)
        assert _period(b.led_events, "D3x") == pytest.approx(want["D3x"], rel=0.002)
        for given, factor in ((None, 1.0), (42e6, 0.5)):       # a caller's own clock still wins
            c = SimpleNamespace(bench=b, plan=b.plan, timer_clock=given)
            assert Cosim._pwm_hz(c, "timer3 ch3") == pytest.approx(factor / want["D1"], rel=1e-6)
    finally:
        b.close()


def test_an_f1s_pwm_that_the_pin_file_does_not_name(work):
    """An F1's registers don't say which peripheral has a pin, and Renode's F1 ports pass nothing on. Catches: the PWM of the F1 dead on the bench and
    in the circuit (0 V in place of 25 %) without a word; in run_firmware, where it can't be shown, the same silence."""
    sch, pins, elf = _made(work, "STM32F103C8T6")
    said = json.loads((work / "STM32F103C8T6.json").read_text(encoding="utf-8"))
    said["pins"]["PB0"] = {"function": "GPIO_Output"}
    (work / "plain.json").write_text(json.dumps(said), encoding="utf-8")
    out = F.run_firmware(sch, elf, str(work / "plain.json"), seconds=0.02, out_dir=str(work / "r"))
    assert not [x for x in out["leds"] if x["led"] == "D1"] and len([n for n in out["not_modelled"] if n.startswith("D1 on PB0")]) == 1, out["not_modelled"]
    b = B.make_bench(sch, elf, str(work / "plain.json"))
    try:
        b.run(0.02)
        pin = b.last["pins"]["PB0"]
        assert (pin["duty"], pin["timer"]) == (0.25, "timer3 ch3"), pin
        assert Cosim._pwm_hz(SimpleNamespace(bench=b, plan=b.plan, timer_clock=None), pin["timer"]) == pytest.approx(72e6 / 100_000)
    finally:
        b.close()


def test_the_clock_tree(work):
    """Against the manuals' rule written out by brute force over every prescaler. Catches: x2 at a prescaler of 1, an assumed prescaler
    that breaks the bus's limit or isn't told, an F0's second prescaler, and a timer's own clock from the pin file ignored."""
    most = {"STM32F072CB": (48, 48), "STM32F103C8": (36, 72), "STM32F401CC": (42, 84), "STM32F407VG": (42, 84), "STM32F411CE": (50, 100),
            "STM32F429ZI": (45, 90), "STM32F746VG": (54, 108), "STM32H753VI": (120, 120), "STM32L072CB": (32, 32)}
    top = {"STM32F072CB": 48, "STM32F103C8": 72, "STM32F401CC": 84, "STM32F407VG": 168, "STM32F411CE": 100, "STM32F429ZI": 180, "STM32F746VG": 216,
           "STM32H753VI": 480, "STM32L072CB": 32}

    def gen(rng):
        part = rng.choice(sorted(most))
        fw = {f"apb{n}_prescaler": rng.choice((1, 2, 4, 8, 16)) for n in (1, 2) if rng.random() < 0.5}
        if rng.random() < 0.2:
            fw["apb1_timer_hz"] = rng.randrange(1, 100) * 1_000_000
        return part, rng.choice((top[part], top[part] / 2, 8, 16)) * 1e6, fw

    def holds(case, out):
        (part, core, fw), (hz, said) = case, out
        ahb = core / 2 if core > 240e6 else core
        for n, timer in ((1, "timer2"), (2, "timer1")):
            of = 1 if part.startswith("STM32F0") else n
            if f"apb{of}_timer_hz" in fw:
                assert hz[timer] == fw[f"apb{of}_timer_hz"]
                continue
            fits = [a for a in (1, 2, 4, 8, 16) if ahb / a <= most[part][n - 1] * 1e6]
            apb = fw.get(f"apb{of}_prescaler") or fits[0]
            assert hz[timer] == round(ahb if apb == 1 else 2 * ahb / apb), (n, apb)
            if f"apb{of}_prescaler" not in fw and apb > 1:
                assert f"APB{n} divided by {apb}" in said[0], said
        assert len(said) <= 1
    P.postcondition(lambda c: K.of_timers(c[2], c[0], c[1], {"timer1": 0x40010000, "timer2": 0x40000000}), gen, holds, seeds=range(200))


def test_a_clock_that_nothing_tells_is_said(work):
    """Catches: SysTick or a timer at Renode's own rate with nothing in not_modelled; a wrong setting taken."""
    sch = board(CHIPS["STM32F405RGT6"][0], "STM32F405RGT6", {"LED_R": "PB0"})
    ex = F.export_renode(sch, str(work / "a"))
    assert len(ex["clock"]) == 1 and "sysclk_hz" in ex["clock"][0] and f"{ex['systick_hz'] / 1e6:g} MHz" in ex["clock"][0], ex["clock"]
    timers = _made(work, "STM32F405RGT6")[2]
    (work / "idle.c").write_text(IDLE, encoding="utf-8")
    subprocess.run([shutil.which("arm-none-eabi-gcc"), "-mcpu=cortex-m4", "-mthumb", "-Os", "-ffreestanding", "-nostdlib", "-T", str(work / "fw.ld"),
                    str(work / "idle.c"), "-o", str(work / "idle.elf")], check=True, capture_output=True)
    for elf, told in ((timers, True), (str(work / "idle.elf"), False)):     # a program that uses neither needs no word about them
        out = F.run_firmware(sch, elf, seconds=0.01, out_dir=str(work / "r"))
        assert out["errors"] == [] and any("sysclk_hz" in n for n in out["not_modelled"]) is told, (told, out["not_modelled"])
    pins = work / "pins.json"
    for bad in ({"apb1_prescaler": 3}, {"apb2_prescaler": True}, {"apb1_timer_hz": "84MHz"}, {"apb2_timer_hz": 5}):
        pins.write_text(json.dumps({"mcu": None, "pins": {}, **bad}), encoding="utf-8")
        with pytest.raises(ValueError, match=next(iter(bad))):
            F.read_firmware(str(pins))


def test_cubemx_clocks_are_read(work):
    """As CubeMX writes them (an F4's tree at 168 MHz and an H7's at 480). Catches: the timers' own clocks in the file ignored, a core behind a
    divided AHB run at SYSCLK, an H7's core at its AHB's."""
    head = "Mcu.Family={}\nMcu.UserName={}\nPA5.Signal=GPIO_Output\n"
    f = work / "a.ioc"
    f.write_text(head.format("STM32F4", "STM32F407VGTx") + "RCC.SYSCLKFreq_VALUE=168000000\nRCC.HCLKFreq_Value=84000000\nRCC.APB1CLKDivider=RCC_HCLK_DIV4\n"
                 "RCC.APB1TimFreq_Value=42000000\nRCC.APB2TimFreq_Value=84000000\n", encoding="utf-8")
    d = F.read_firmware(str(f))
    assert {k: v for k, v in d.items() if "_" in k} == {"sysclk_hz": 84_000_000, "apb1_prescaler": 4, "apb1_timer_hz": 42_000_000, "apb2_timer_hz": 84_000_000}
    f.write_text(head.format("STM32H7", "STM32H753VITx") + "RCC.SYSCLKFreq_VALUE=480000000\nRCC.HCLKFreq_Value=240000000\nRCC.Tim1OutputFreq_Value=240000000\n",
                 encoding="utf-8")
    d = F.read_firmware(str(f))
    assert (d["sysclk_hz"], d["apb1_timer_hz"]) == (480_000_000, 240_000_000)


# the APBs' most as a part of the AHB's, from "General operating conditions" of the datasheets of F100, F101, F102, F103, F105, F401, F407, F413, F423,
# F446, F723, H723, H743 and L072: (APB1, APB2); by family where all of its lines agree
APB_OF_AHB = {"F0": (1, 1), "F100": (1, 1), "F101": (1, 1), "F1": (1 / 2, 1), "F401": (1 / 2, 1), "F41": (1 / 2, 1), "F423": (1 / 2, 1), "F405": (1 / 4, 1 / 2),
              "F407": (1 / 4, 1 / 2), "F415": (1 / 4, 1 / 2), "F417": (1 / 4, 1 / 2), "F4": (1 / 4, 1 / 2), "F7": (1 / 4, 1 / 2), "H7": (1 / 2, 1 / 2), "L0": (1, 1)}


def test_no_chip_is_judged_by_another_lines_limits():
    """Every STM32 of KiCad's libraries, against the clock that KiCad has from ST for that very symbol. Catches: a line that falls through to its
    neighbour's row (F413 held to an F405's 42 MHz, H723 to an H743's 120, F100 to an F103's 72), and a line without a row that is judged all the same."""
    names, judged = 0, set()
    for f in sorted(SYMBOL_DIR.glob("MCU_ST_STM32*.kicad_sym")):
        for block in f.read_text(encoding="utf-8").split("\n\t(symbol ")[1:]:
            name, mhz = re.match(r'"([^"]+)"', block)[1], re.search(r'"Description" "[^"]*?(\d+) MHz', block)
            names, line = names + 1, name[5:9]
            if (row := K.limits(name)) is None:
                assert K.of_timers({}, name, 24e6, {"timer2": 0x40000000})[0] == {} and K.apb_clocks({"sysclk_hz": 24_000_000}, name) is None, name
                assert K.over({"sysclk_hz": 900_000_000, "apb1_prescaler": 1}, name) == [], name
                continue
            judged.add(line)
            if mhz:
                assert row[0] in ({int(mhz[1]), int(mhz[1]) / 2} if line[:2] == "H7" else {int(mhz[1])}), (name, row, mhz[1])
            part = next(v for k, v in sorted(APB_OF_AHB.items(), key=lambda x: -len(x[0])) if line.startswith(k))
            assert row[1:] == (row[0] * part[0], row[0] * part[1]), (name, row)
    assert names > 1000 and len(judged) == len(K.LIMITS), (names, set(K.LIMITS) - judged)      # and no row for a chip that there isn't


@pytest.mark.parametrize("part, mhz, apb1, apb2, slow", [("STM32F413CGU6", 100, 2, 1, []), ("STM32F423CHU6", 100, 2, 1, []), ("STM32H723VGT6", 550, 2, 2, []),
                                                         ("STM32F413CGU6", 100, 1, 1, ["APB1"]), ("STM32F102C8T6", 48, 1, 1, ["APB1"]), ("STM32F100C8T6", 24, 1, 1, []),
                                                         ("STM32H7A3VIT6", 280, 2, 1, ["APB2"]), ("STM32F205RET6", 120, 1, 1, None)])
def test_the_clocks_of_a_right_program_pass(part, mhz, apb1, apb2, slow):
    """The settings that each datasheet allows at full speed. Catches: right firmware failed by a neighbour's limits; an APB too fast let through; a chip
    whose limits aren't known here passed in silence (slow None: it has to be named as not checked)."""
    S = SimpleNamespace(parts={"U1": {"description": f"{mhz} MHz"}}, mcu="U1", part_names=[part])
    findings, unknown = R._clock_rules(S, {"sysclk_hz": mhz * 1_000_000, "apb1_prescaler": apb1, "apb2_prescaler": apb2})
    assert [f["why"][:4] for f in findings] == (slow or []), findings
    assert [part in u["why"] and "apb2_prescaler" in u["why"] for u in unknown] == [True] * (slow is None), unknown


def test_the_clock_a_program_sets_is_read_from_its_registers():
    """Settings written into the registers by the reference manuals' layouts (RM0091, RM0090, RM0376), and their Hz by the clock tree's formula. Catches: a
    field at a neighbour's bits, PLLP's code taken for the divisor, the fixed HSI/2 of an F0 forgotten, HPRE's gap (no 32) missed, an L0's MSI range."""
    dividers = [1, 2, 4, 8, 16, 64, 128, 256, 512]

    def gen(rng):
        series, hse, ahb = rng.choice(["stm32f0", "stm32f4", "stm32f7", "stm32l0"]), rng.choice([None, 8e6, 12e6, 25e6]), rng.choice(dividers)
        hpre = dividers.index(ahb) + 7 if ahb > 1 else rng.randrange(8)
        wrote = []
        if series == "stm32f0":
            mul, div, sw, src = rng.randint(2, 16), rng.randint(1, 16), rng.randrange(4), rng.randrange(4)
            pll = (8e6 / 2, 8e6 / div, hse and hse / div, 48e6 / div)[src]
            hz = (8e6, hse, pll and pll * mul, 48e6)[sw]
            regs, wrote = {"CFGR": sw | sw << 2}, [(0x04, hpre << 4 | src << 15 | mul - 2 << 18 | sw), (0x2C, div - 1)]
        elif series == "stm32l0":
            (code, mul), div, sw, high, by4, msi = rng.choice(list(enumerate((3, 4, 6, 8, 12, 16, 24, 32, 48)))), rng.randint(2, 4), rng.randrange(4), rng.random() < 0.5, rng.random() < 0.3, rng.randrange(7)
            hsi = 4e6 if by4 else 16e6
            hz = (65536 * 2 ** msi, hsi, hse, (hse if high else hsi) and (hse if high else hsi) * mul / div)[sw]
            regs = {"CR": by4 << 3 | 1, "ICSCR": msi << 13 | 0x10, "CFGR": sw | hpre << 4 | high << 16 | code << 18 | div - 1 << 22}
        else:
            m, n, p, r, sw, high = rng.randint(2, 63), rng.randint(50, 432), rng.choice([2, 4, 6, 8]), rng.randint(2, 7), rng.randrange(4), rng.random() < 0.5
            vco = (hse if high else 16e6) and (hse if high else 16e6) / m * n
            hz = (16e6, hse, vco and vco / p, vco and vco / r)[sw]
            regs = {"PLLCFGR": m | n << 6 | p // 2 - 1 << 16 | high << 22 | 7 << 24 | r << 28, "CFGR": sw | sw << 2 | hpre << 4 | 5 << 10}
        return series, regs, wrote, hse, hz and hz / ahb
    P.matches_reference(lambda c: K.core_clocks(*c[:4])[0][0], lambda c: c[4], gen, eq=lambda a, b: a == b or None not in (a, b) and a == pytest.approx(b, rel=1e-9), seeds=range(400))
    assert K.core_clocks("stm32h7", {}, [], None) is None


def test_an_f0_whose_clock_is_set_more_than_once_is_judged_by_where_it_ends():
    """An F0's program that goes over one to three settings to its last one, each field written by itself onto what Renode gives back of the register (SW
    alone), or the whole register at once. Catches: the bits of all the writes taken together (x6, then x12 read as x16: right firmware failed), and
    a pin file with a clock that no value written makes let through."""
    def gen(rng):
        wrote = []
        for _ in range(rng.randint(1, 3)):
            mul, ahb, src = rng.randint(2, 12), rng.choice([1, 2, 4]), rng.choice([0, 2])      # PLL times, AHB divider, PLLSRC (HSI/2, HSE)
            fields = [src << 15, mul - 2 << 18, {1: 0, 2: 8, 4: 9}[ahb] << 4]
            wrote += [(0, 1)] + ([(4, sum(fields))] if rng.random() < 0.5 else [(4, f) for f in rng.sample(fields, 3)]) + [(0, 1 | 1 << 24), (4, rng.choice([2, sum(fields) | 2]))]
        return wrote, (8e6 if src else 4e6) * mul / ahb

    def told(wrote, hz):
        return K.disagrees({"sysclk_hz": hz}, "STM32F072CBT6", K.core_clocks("stm32f0", {"CFGR": 10}, wrote, 8e6))
    P.postcondition(lambda c: (told(c[0], c[1]), told(c[0], 47e6)), gen, lambda c, said: said[0] == (None, None) and "sysclk_hz 47 MHz" in (said[1][0] or ""), seeds=range(300))
    for pin_file in (8e6, 16e6, 48e6):              # one setting has one answer, whichever clock another reading of the bits would give
        assert "core at 96 MHz (PLL from HSE)" in told([(0, 1), (4, 2 << 15 | 10 << 18), (0, 1 | 1 << 24), (4, 2)], pin_file)[0]


@pytest.mark.parametrize("chip, flag, mhz", [("STM32F072CBT6", "-DPLL_F0", 48), ("STM32F405RGT6", "-DPLL_F4", 84)])
def test_a_pll_that_the_pin_file_does_not_know_is_told(work, chip, flag, mhz):
    """The program raises the clock, the pin file still has the old one: PWM and ticks ran six times too slow with errors []. Catches: that silence, and
    a complaint where the two agree or the crystal's frequency isn't known."""
    sch, pins, elf = _made(work, chip, "", flag)
    said = json.loads((work / f"{chip}.json").read_text(encoding="utf-8"))
    for hz, wrong in ((mhz, False), (8, True)):
        (work / "p.json").write_text(json.dumps({**said, "sysclk_hz": hz * 1_000_000}), encoding="utf-8")
        out = F.run_firmware(sch, elf, str(work / "p.json"), seconds=0.01, out_dir=str(work / "r"))
        assert [f"core at {mhz} MHz (PLL from HSI)" in e and "sysclk_hz 8 MHz" in e for e in out["errors"]] == [True] * wrong, out["errors"]
        assert not [n for n in out["not_modelled"] if n.startswith("clock:")], out["not_modelled"]
