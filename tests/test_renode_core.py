"""Interrupts in Renode's ARM core, with a program of a few lines against what the Cortex-M manual says: a pending interrupt is taken before the
next instruction, and the program goes on after it.

Renode 1.17.1 left the core in its handler without running one instruction of it when the interrupt came from an instruction right before a
wfi, a wfe or a loop of one jump: ST's own example of a timer interrupt (main() ends by forcing an update, then loops) never blinked.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.sim import firmware as F, renode_chip
from kicad_mcp.sim.backend_renode import Renode

ROOT = Path(__file__).resolve().parents[1]
C = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
extern uint32_t _estack;
void Irq(void) { R(0x20000800)++; }
void Reset_Handler(void)
{
    R(0x20000800) = R(0x20000804) = 0; R(0xE000E100) = 1 << 15;
    for (int i = 0; i < 3; i++) { R(0xE000E200) = 1 << 15; PAUSE; R(0x20000804)++; }
    R(0xE000E200) = 1 << 15;
    for (;;) { }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[32] = {&_estack, Reset_Handler, [16 + 15] = Irq};
"""
LD = """MEMORY { FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 16K RAM (rwx) : ORIGIN = 0x20000000, LENGTH = 4K }
_estack = 0x20001000; SECTIONS { .text : { KEEP(*(.isr_vector)) *(.text*) *(.rodata*) } > FLASH .bss (NOLOAD) : { *(.bss*) } > RAM }
"""
CORES = {"cortex-m0": "stm32f072", "cortex-m4": "stm32f4", "cortex-m7": "stm32f746"}


@pytest.fixture(scope="module")
def renode(tmp_path_factory):
    r = Renode(log=tmp_path_factory.mktemp("core") / "renode.log")
    yield r
    r.close()


@pytest.mark.parametrize("core", CORES)
def test_an_interrupt_right_before_the_core_waits_is_served(tmp_path, renode, core):
    """Catches: the handler never run after `pend; loop` and `pend; wfe`, or the program not going on after it."""
    (tmp_path / "a.c").write_text(C, encoding="utf-8")
    (tmp_path / "a.ld").write_text(LD, encoding="utf-8")
    gcc = shutil.which("arm-none-eabi-gcc")
    assert gcc, "arm-none-eabi-gcc is needed to build the test firmware"
    for name, pause in (("isb", '__asm__("isb")'), ("wfe", '__asm__("wfe")')):
        elf = tmp_path / f"{name}.elf"
        subprocess.run([gcc, f"-mcpu={core}", "-mthumb", "-Os", "-ffreestanding", "-nostdlib", f"-DPAUSE={pause}", "-T", str(tmp_path / "a.ld"),
                        str(tmp_path / "a.c"), "-o", str(elf)], check=True, capture_output=True)
        for c in ("Clear", "mach create", f"machine LoadPlatformDescription @platforms/cpus/{CORES[core]}.repl", f"sysbus LoadELF @{elf.as_posix()}", F.LOADED):
            renode.cmd(c, 60)
        renode.cmd('emulation RunFor "0.001"')
        assert [int(renode.cmd(f"sysbus ReadDoubleWord {a:#x}"), 16) for a in (0x20000800, 0x20000804)] == [4, 3], name


def built(tmp_path, name: str, code: str, core: str, flags=(), flash: str = "0x08000000") -> str:
    """The ELF of a few lines of C: HEAD before them, `vectors` after them."""
    (tmp_path / f"{name}.c").write_text(code, encoding="utf-8")
    (tmp_path / "a.ld").write_text(LD.replace("0x08000000", flash), encoding="utf-8")
    elf = tmp_path / f"{name}.elf"
    subprocess.run([shutil.which("arm-none-eabi-gcc") or "arm-none-eabi-gcc", f"-mcpu={core}", "-mthumb", "-Os", "-ffreestanding", "-nostdlib", *flags, "-T", str(tmp_path / "a.ld"),
                    str(tmp_path / f"{name}.c"), "-lgcc", "-o", str(elf)], check=True, capture_output=True)
    return elf.as_posix()


def machine(renode, tmp_path, part: str, elf: str) -> str:
    """This program on a bare chip with boardman's models, in an emptied Renode. Returns the chip's name here."""
    cpu = F.renode_cpu(part)
    models, _ = renode_chip.write(cpu, tmp_path, part, {"said": None, "hse": None}, F.renode_cpus)
    for c in ("Clear", *renode_chip.load_models(models, F.renode_exe()), "mach create", f"machine LoadPlatformDescription @{(tmp_path / cpu).as_posix()}.repl",
              f"sysbus LoadELF @{elf}", F.LOADED):
        renode.cmd(c, 60)
    return cpu


def board(renode, tmp_path, more: str = ""):
    """What boardman runs in Renode's Python to drive the board's side of the pins."""
    (tmp_path / "board.py").write_text("_m = monitor.Machine\n" + F.BOARD_PY + more, encoding="utf-8")
    renode.py(f"execfile('{(tmp_path / 'board.py').as_posix()}')")


def word(renode, at: int) -> int:
    return int(re.search(r"0x[0-9A-Fa-f]+", renode.cmd(f"sysbus ReadDoubleWord {at:#x}"))[0], 16)


WAITS = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
extern uint32_t _estack;
void Reset_Handler(void)
{
    R(0x20000800) = R(0x20000804) = 0; R(0xE000E014) = RELOAD - 1; R(0xE000E018) = 0; R(0xE000E010) = 5;
    for (;;) { while (!(R(0xE000E010) & 1 << 16)) { ALSO; } R(0x20000800)++; }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[32] = {&_estack, Reset_Handler};
"""


@pytest.mark.parametrize("part, core, hz", [("STM32F072CBT6", "cortex-m0", 8_000_000), ("STM32F411CEU6", "cortex-m4", 16_000_000)])
def test_a_wait_for_systicks_flag_is_skipped_and_nothing_else_is(tmp_path, renode, part, core, hz):
    """LL_mDelay's loop at the chip's clock after reset. Catches: the time counted wrong because of the skip, no skip (each look calls the model, which
    made half a second of such a program take 20 s), and a loop that counts its looks taken for a plain wait, which would then count too few."""
    for name, also in (("plain", ""), ("counts", "R(0x20000804)++")):
        machine(renode, tmp_path, part, built(tmp_path, name, WAITS, core, (f"-DRELOAD={hz // 1000}", f"-DALSO={also}")))
        renode.cmd('emulation RunFor "0.1005"', 60)
        skipped = int(re.search(r"0x[0-9A-Fa-f]+", renode.cmd("sysbus.polls Skipped"))[0], 16)
        assert word(renode, 0x20000800) == 100, (part, name)
        assert (skipped > 90_000, word(renode, 0x20000804) > 50_000) == (not also, bool(also)), (part, name, skipped, word(renode, 0x20000804))


EXTI = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
extern uint32_t _estack;
void Irq(void) { R(0x20000800)++; R(EXTI + 0x14) = 2; }
void Reset_Handler(void)
{
    R(0x20000800) = 0; R(PORTS) |= 7;
#ifdef ANALOG                                       /* an L0's pins are analog after a reset: made inputs */
    for (int i = 0; i < 3; i++) R(ANALOG + 0x400 * i) &= ~(3 << 2);
#endif
    R(APB2) |= 1 << CLOCK; R(SYSCFG + 8) = 2 << 4;        /* line 1 from port C */
    R(EXTI) |= 2; R(EXTI + 8) |= 2; R(0xE000E100) = 1 << LINE;
    for (;;) __asm__("wfi");
}
__attribute__((section(".isr_vector"), used)) const void *vectors[32] = {&_estack, Reset_Handler, [16 + LINE] = Irq};
"""


@pytest.mark.parametrize("part, core, where", [
    ("STM32F072CBT6", "cortex-m0", "PORTS=0x40021014 APB2=0x40021018 CLOCK=0 SYSCFG=0x40010000 EXTI=0x40010400 LINE=5"),
    ("STM32F411CEU6", "cortex-m4", "PORTS=0x40023830 APB2=0x40023844 CLOCK=14 SYSCFG=0x40013800 EXTI=0x40013C00 LINE=7"),
    ("STM32L072CBT6", "cortex-m0plus", "ANALOG=0x50000000 PORTS=0x4002102C APB2=0x40021034 CLOCK=0 SYSCFG=0x40010000 EXTI=0x40010400 LINE=5"),
    ("STM32F103C8T6", "cortex-m3", "PORTS=0x40021018 APB2=0x40021018 CLOCK=0 SYSCFG=0x40010000 EXTI=0x40010400 LINE=7"),
])
def test_an_external_interrupt_comes_from_the_port_that_was_chosen(tmp_path, renode, part, core, where):
    """PA1, PB1 and PC1 raised in turn with line 1 set to port C. Addresses and interrupt numbers: the manuals' memory maps and vector tables. Catches: every
    port's pin 1 on the line, as in Renode's files for the F0, F4 and L0, so that a signal on another port runs the handler."""
    defs = [f"-D{x}" for x in where.split()]
    machine(renode, tmp_path, part, built(tmp_path, "exti", EXTI, core, defs))
    renode.cmd('emulation RunFor "0.001"')
    seen = []
    for port in "ABC":
        for level in ("true", "false"):
            renode.cmd(f"sysbus.gpioPort{port} OnGPIO 1 {level}")
            renode.cmd('emulation RunFor "0.001"')
        seen.append(word(renode, 0x20000800))
    assert seen == [0, 0, 1], (part, seen)


READS = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define ADC 0x40012400
extern uint32_t _estack;
static uint32_t read(int ch)
{
#if F1
    R(ADC + 0x34) = ch; R(ADC + 8) |= 1 << 20 | 7 << 17; R(ADC + 8) |= 1 << 22;
    while (!(R(ADC) & 2)) { }
    return R(ADC + 0x4C);
#else
    R(ADC + 0x28) = 1 << ch; R(ADC + 8) |= 4;
    while (!(R(ADC) & 4)) { }
    return R(ADC + 0x40);
#endif
}
void Reset_Handler(void)
{
#if F1
    R(0x40021018) |= 1 << 9; R(ADC + 8) = 1;
#else
    R(APB2) |= 1 << 9; R(ADC + 8) = 1u << 31; while (R(ADC + 8) >> 31) { }
    R(ADC + 8) |= 1; while (!(R(ADC) & 1)) { }
#endif
    for (;;) { R(0x20000800) = read(1); R(0x20000804) = read(9); }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[32] = {&_estack, Reset_Handler};
"""


@pytest.mark.parametrize("part, core, flags", [("STM32F072CBT6", "cortex-m0", ["-DAPB2=0x40021018"]), ("STM32L072CBT6", "cortex-m0plus", ["-DAPB2=0x40021034"]),
                                               ("STM32F103C8T6", "cortex-m3", ["-DF1=1"])])
def test_the_adc_reads_the_volts_on_its_pins(tmp_path, renode, part, core, flags):
    """PA1 and PB1 by the start-up of each manual's ADC chapter (calibrate, enable, wait for ready, convert). Catches: the L0 with the F1's kind of ADC, as in
    Renode's file, where the program waits for a ready bit that never comes; volts that don't reach the model."""
    cpu = machine(renode, tmp_path, part, built(tmp_path, "adc", READS, core, flags))
    board(renode, tmp_path)
    adc, top, channels = F.RENODE_ADC[cpu]
    for volts in ((1.0, 2.5), (3.3, 0.0)):
        for pin, v in zip(("PA1", "PB1"), volts):
            renode.cmd(F._lasting(f"sysbus.{adc} SetVoltage {round(v * 1e6)} {channels[pin]}"))
        renode.cmd('emulation RunFor "0.002"')
        assert [word(renode, a) for a in (0x20000800, 0x20000804)] == pytest.approx([v / top * 4095 for v in volts], abs=1.5), (part, volts)


TOGGLES = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
extern uint32_t _estack;
void Reset_Handler(void)
{
    R(0x40021014) |= 1 << 17; R(0x48000000) = 1;
    for (;;) { R(0x48000014) ^= 1; for (int i = 0; i < 20; i++) __asm__ volatile("nop"); }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[32] = {&_estack, Reset_Handler};
"""


def test_a_change_of_a_pin_has_the_time_of_its_instruction(tmp_path, renode):
    """A pin toggled every 12 us or so, the same loop each time. Catches: the time of the slice (100 us) the change was in, so that several changes came at once
    and a period was off by up to 100 us."""
    machine(renode, tmp_path, "STM32F072CBT6", built(tmp_path, "toggles", TOGGLES, "cortex-m0"))
    board(renode, tmp_path, """
_at = []
_m['sysbus.gpioPortA'].Connections[0].AddStateChangedHook(lambda level: _at.append(_now()))
""")
    renode.cmd('emulation RunFor "0.003"')
    at = [float(x) for x in renode.py("print(' '.join([repr(t) for t in _at]))").split() if x[0].isdigit()]
    gaps = [b - a for a, b in zip(at[1:], at[2:])]          # not from the first: the start-up is in the same block
    assert len(at) > 100 and max(gaps) - min(gaps) < 1e-7, (len(at), min(gaps), max(gaps))


def test_the_recipes_that_boardmans_own_stm32_models_use_are_modelgens():
    """An installed boardman has no modelgen/, so the recipes are there twice. Catches: one of them corrected and not the other."""
    used = sorted((ROOT / "kicad_mcp" / "data" / "renode" / "chips").glob("adc_*.json"))
    assert used
    for f in used:
        assert f.read_bytes() == (ROOT / "modelgen" / "adc" / "recipes" / f.name[len("adc_"):]).read_bytes(), f.name


NRF_TIMER = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define T 0x40008000
extern uint32_t _estack;
#define N(i) R(0x20000800 + 4 * (i))
void Irq(void)
{
    for (int i = 0; i < 3; i++) if (R(T + 0x140 + 4 * i)) { R(T + 0x140 + 4 * i) = 0; (void)R(T + 0x140 + 4 * i); N(i)++; }
}
void Reset_Handler(void)
{
    for (int i = 0; i < 8; i++) N(i) = 0;
    R(T + 0x508) = BITMODE; R(T + 0x510) = 4; R(T + 0x540) = 1000; R(T + 0x544) = 250; R(T + 0x548) = 1001;
    R(T + 0x200) = SHORTS; R(T + 0x304) = 7 << 16; R(0xE000E100) = 1 << 8; R(T) = 1;
    for (;;) { R(T + 0x4C) = 1; N(3) = R(T + 0x54C); }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[32] = {&_estack, Reset_Handler, [16 + 8] = Irq};
"""


def test_an_nrf52_timer_clears_and_stops_itself(tmp_path, renode):
    """Counting at 1 MHz for 10.1 ms: cleared at 1000, a compare at 250 comes as often and one at 1001 never; stopped at 250, that one comes
    once; 8 bits wide, it
    matches 1000's low byte (232) every 256. Catches: Renode's timer, without SHORTS and BITMODE."""
    for name, shorts, bits, want in (("clear", 1, 3, [10, 10, 0]), ("stop", 1 << 9, 3, [0, 1, 0]), ("byte", 0, 1, [39, 39, 39])):
        elf = built(tmp_path, name, NRF_TIMER, "cortex-m4", [f"-DSHORTS={shorts}", f"-DBITMODE={bits}"], "0")
        machine(renode, tmp_path, "nRF52840", elf)
        renode.cmd('emulation RunFor "0.0101"')
        assert [word(renode, 0x20000800 + 4 * i) for i in range(3)] == want, name
        assert word(renode, 0x2000080C) < (1001 if bits == 3 else 256) or name == "stop"


TIMERS = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define H(a) (*(volatile uint16_t *)(a))
extern uint32_t _estack;
#define N(i) R(0x20000800 + 4 * (i))
#define TIM2 0x40000000
#define TIM3 0x40000400
static const uint32_t table[8] = {11, 22, 33, 44, 55, 66, 77, 88};
void Irq(void) { R(TIM3 + 0x10) = ~1u; (void)R(TIM3 + 0x10); N(0)++; }
void Reset_Handler(void)
{
    for (int i = 0; i < 8; i++) N(i) = 0;
    R(APB1) |= 3; R(AHB) |= DMAON;
    R(TIM3 + 0x28) = HZ / 1000000 - 1; R(TIM3 + 0x2C) = 999; R(TIM3 + 0x14) = 1; R(TIM3 + 0x10) = 0;    /* 1 us a count, 1000 a period */
    R(TIM3 + 0x18) = 6 << 4 | 1 << 3; R(TIM3 + 0x34) = 250; R(TIM3 + 0x20) = 1;                          /* PWM 1 on channel 1, 25 % */
    R(TIM3 + 4) = 2 << 4;                                                                                  /* TRGO at each update ... */
    R(TIM2 + 8) = 2 << 4 | 7; R(TIM2) = 1;                                                                 /* ... which TIM2 counts */
#ifdef STREAM
    R(DMA + 0x10 + 0x18 * STREAM + 4) = 8; R(DMA + 0x10 + 0x18 * STREAM + 8) = 0x20000810; R(DMA + 0x10 + 0x18 * STREAM + 12) = (uint32_t)table;
    R(DMA + 0x10 + 0x18 * STREAM) = 5 << 25 | 2 << 13 | 2 << 11 | 1 << 10 | 1 << 6 | 1;
#else
    R(DMA + 8 + 20 * CHANNEL + 4) = 8; R(DMA + 8 + 20 * CHANNEL + 8) = 0x20000810; R(DMA + 8 + 20 * CHANNEL + 12) = (uint32_t)table;
    R(DMA + 8 + 20 * CHANNEL) = 2 << 10 | 2 << 8 | 1 << 7 | 1 << 4 | 1;
#endif
    R(0xE000E100 + 4 * (LINE / 32)) = 1 << LINE % 32;
    R(TIM3 + 0xC) = 1 | 1 << 8; R(TIM3) = 1 | ONCE << 3;
    for (;;) { N(1) = R(TIM2 + 0x24); N(2) = R(TIM3) & 1; N(3) = R(LEFT); }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[48] = {&_estack, Reset_Handler, [16 + LINE] = Irq};
"""
OF_F0 = ["-DAPB1=0x4002101C", "-DAHB=0x40021014", "-DDMAON=1", "-DHZ=8000000", "-DDMA=0x40020000", "-DCHANNEL=2", "-DLEFT=0x40020034"]
OF_F4 = ["-DAPB1=0x40023840", "-DAHB=0x40023830", "-DDMAON=1<<21", "-DHZ=16000000", "-DDMA=0x40026000", "-DSTREAM=2", "-DLEFT=0x40026044"]


@pytest.mark.parametrize("part, core, flags", [("STM32F072CBT6", "cortex-m0", [*OF_F0, "-DLINE=16"]), ("STM32F103C8T6", "cortex-m3", [*OF_F0, "-DLINE=29"]),
                                               ("STM32F411CEU6", "cortex-m4", [*OF_F4, "-DLINE=29"]), ("STM32F746ZGT6", "cortex-m7", [*OF_F4, "-DLINE=29"])])
def test_a_timer_counts_drives_a_pin_a_dma_and_another_timer(tmp_path, renode, part, core, flags):
    """1000 counts of 1 us for 10.1 ms, and the same as one pulse. Catches: 999 counts a period (Renode's timer), an output that isn't high for 250 of
    1000, a DMA that runs on past its eight words or at interrupts, TRGO without an edge, one-pulse mode that goes on."""
    for name, once, want in (("on", 0, [10, 10, 1, 0, 88]), ("once", 1, [1, 1, 0, 7, 11])):
        machine(renode, tmp_path, part, built(tmp_path, name, TIMERS, core, [*flags, f"-DONCE={once}"]))
        board(renode, tmp_path, """
_at = []
_m['sysbus.timer3'].Connections[0].AddStateChangedHook(lambda level: _at.append((_now(), level)))
""")
        renode.cmd('emulation RunFor "0.0101"')
        assert [word(renode, 0x20000800 + 4 * i) for i in range(5)] == want, (part, name)
        if not once:
            edges = eval(renode.py("print('>%r' % _at)").split(">", 1)[1].split("]")[0] + "]")
            gaps = [(a[1], b[0] - a[0]) for a, b in zip(edges[1:], edges[2:])]          # not from the first: the start-up is in the same block
            assert len(gaps) >= 17 and [g for _, g in gaps] == pytest.approx([250e-6 if high else 750e-6 for high, _ in gaps], abs=1e-7), (part, edges)


ENCODER = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
extern uint32_t _estack;
#define TIM3 0x40000400
void Reset_Handler(void)
{
    R(0x4002101C) |= 2; R(TIM3 + 0x2C) = 99; R(TIM3 + 0x18) = 0x0101; R(TIM3 + 8) = MODE; R(TIM3) = 1;
    for (;;) { R(0x20000800) = R(TIM3 + 0x24); R(0x20000804) = R(TIM3) >> 4 & 1; }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[32] = {&_estack, Reset_Handler};
"""


def test_a_timer_counts_an_encoder(tmp_path, renode):
    """Three quadrature cycles forward, four back, from 0 with a top of 99 (RM0091 18.3.12): four counts a cycle on both inputs' edges, two on one's. Catches: the
    wrong way round, and a counter that goes below 0 in place of to its top."""
    forward = [(0, True), (1, True), (0, False), (1, False)]
    back = [(1, True), (0, True), (1, False), (0, False)]
    for mode, per_cycle in ((3, 4), (1, 2), (2, 2)):
        machine(renode, tmp_path, "STM32F072CBT6", built(tmp_path, f"m{mode}", ENCODER, "cortex-m0", [f"-DMODE={mode}"]))
        for cycles, steps, want, down in ((3, forward, 3 * per_cycle, 0), (4, back, 100 - per_cycle, 1)):
            renode.cmd('emulation RunFor "0.0005"')
            for _ in range(cycles):
                for line, level in steps:
                    renode.cmd(f"sysbus.timer3 OnGPIO {line} {str(level).lower()}")
            renode.cmd('emulation RunFor "0.0005"')
            assert [word(renode, 0x20000800), word(renode, 0x20000804)] == [want, down], (mode, cycles)


FLASH = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define H(a) (*(volatile uint16_t *)(a))
#define F 0x40022000
extern uint32_t _estack;
void Reset_Handler(void)
{
    R(F + 0x10) = 1; R(0x20000800) = R(F + 0x10);                                     /* locked: stays so */
    R(F + 4) = 0x45670123; R(F + 4) = 0xCDEF89AB; R(0x20000804) = R(F + 0x10);
    R(F + 0x10) = 1; H(0x08002000) = 0x1234; H(0x08002400) = 0x5678; H(0x08002800) = 0x9ABC; R(F + 0x10) = 0;
    R(F + 0x10) = 2; R(F + 0x14) = 0x08002000; R(F + 0x10) = 2 | 1 << 6; while (R(F + 0xC) & 1) { } R(F + 0x10) = 0;
    R(0x20000808) = H(0x08002000); R(0x2000080C) = H(0x08002400); R(0x20000810) = H(0x08002800);
    R(F + 0x10) = 1 << 7; R(0x20000814) = R(F + 0x10);
    for (;;) { }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[32] = {&_estack, Reset_Handler};
"""


@pytest.mark.parametrize("part, core, second", [("STM32F072CBT6", "cortex-m0", 0xFFFF), ("STM32F103C8T6", "cortex-m3", 0x5678)])
def test_a_page_of_flash_is_erased_and_written(tmp_path, renode, part, core, second):
    """A page is 2 KB on an F072 and 1 KB on an F103C8. Catches: registers that stay 0 (Renode's F0), no unlocking, and the other chip's page."""
    machine(renode, tmp_path, part, built(tmp_path, "flash", FLASH, core))
    renode.cmd('emulation RunFor "0.001"')
    assert [word(renode, 0x20000800 + 4 * i) for i in range(6)] == [0x80, 0, 0xFFFF, second, 0x9ABC, 0x80], part


@pytest.mark.parametrize("part, core", [("STM32F072CBT6", "cortex-m0"), ("STM32F103C8T6", "cortex-m3"), ("STM32F411CEU6", "cortex-m4"), ("STM32F746ZGT6", "cortex-m7"),
                                        ("STM32H753ZIT6", "cortex-m7"), ("STM32L072CBT6", "cortex-m0plus"), ("nRF52840", "cortex-m4")])
def test_a_machine_with_boardmans_models_can_be_saved(tmp_path, renode, part, core):
    """Saved, loaded and run on, it goes on counting. Catches: something in a model or a hook that Renode can't write, which ends Renode."""
    elf = built(tmp_path, "saved", WAITS, core, ("-DRELOAD=8000", "-DALSO="), "0" if part == "nRF52840" else "0x08000000")
    machine(renode, tmp_path, part, elf)
    renode.cmd("logLevel 3")                # what it logs while it loads can hide the prompt
    renode.cmd('emulation RunFor "0.01"', 60)
    was = word(renode, 0x20000800)
    for c in (f"Save @{(tmp_path / 'a.save').as_posix()}", "Clear", f"Load @{(tmp_path / 'a.save').as_posix()}", "mach set 0"):
        renode.cmd(c, 60)
    assert word(renode, 0x20000800) == was
    renode.cmd('emulation RunFor "0.01"', 60)
    assert word(renode, 0x20000800) > was + 2, part
    renode.cmd("logLevel 1")


I2C = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
extern uint32_t _estack;
#define CR1 R(0x40005400)
#define CR2 R(0x40005404)
#define DR R(0x40005410)
#define SR1 R(0x40005414)
#define SR2 R(0x40005418)
#define OUT(i) ((volatile uint8_t *)0x20000800)[i]
enum { START = 1 << 8, STOP = 1 << 9, ACK = 1 << 10, POS = 1 << 11, SB = 1, ADDR = 2, BTF = 4, RXNE = 1 << 6, TXE = 1 << 7 };
static void until(uint32_t bit) { while (!(SR1 & bit)) { } }
static void from(uint8_t reg)
{
    CR1 |= START; until(SB); DR = 0x76 << 1; until(ADDR); (void)SR2;
    until(TXE); DR = reg; until(BTF);
    CR1 |= START | ACK; until(SB); DR = 0x76 << 1 | 1;
}
static void read(uint8_t reg, int n, volatile uint8_t *to)          /* RM0008 26.3.3 and AN2824: one byte, two, and more */
{
    from(reg);
    if (n == 2) CR1 |= POS;
    until(ADDR);
    if (n == 1) { CR1 &= ~ACK; (void)SR2; CR1 |= STOP; until(RXNE); *to = DR; return; }
    (void)SR2;
    if (n == 2) { CR1 &= ~ACK; until(BTF); CR1 |= STOP; *to++ = DR; *to = DR; CR1 &= ~POS; return; }
    while (n > 3) { until(RXNE); *to++ = DR; n--; }
    until(BTF); CR1 &= ~ACK; *to++ = DR; until(BTF); CR1 |= STOP; *to++ = DR; until(RXNE); *to = DR;
}
static void write(uint8_t reg, uint8_t v)                             /* and the next START beside a STOP that isn't over */
{
    CR1 |= START; until(SB); DR = 0x76 << 1; until(ADDR); (void)SR2; DR = reg; until(TXE); DR = v; until(TXE); CR1 |= STOP;
}
void Reset_Handler(void)
{
    for (int i = 0; i < 64; i++) OUT(i) = 0;
    R(APB1) |= 1 << 21; R(AHB) |= DMAON; CR2 = HZ / 1000000; R(0x4000541C) = HZ / 200000; CR1 = 1;
    for (int i = 0; i < 6; i++) read(0x88 + i, 1, &OUT(i));
    read(0x88, 2, &OUT(8)); read(0x88, 6, &OUT(16));
    write(0xF2, 5); read(0xF2, 1, &OUT(6));
    R(0xE000E014) = 0xFFFFFF; R(0xE000E018) = 0; R(0xE000E010) = 5;
    while (SR2 & 2) { }
    uint32_t t = R(0xE000E018); read(0x88, 3, &OUT(24)); while (SR2 & 2) { } R(0x20000840) = t - R(0xE000E018);
#ifdef STREAM
    R(0x40026000 + 0x14) = 6; R(0x40026000 + 0x18) = 0x40005410; R(0x40026000 + 0x1C) = 0x20000820; R(0x40026000 + 0x10) = 1 << 25 | 1 << 10 | 1;
#else
    R(0x40020084) = 6; R(0x40020088) = 0x40005410; R(0x4002008C) = 0x20000820; R(0x40020080) = 1 << 7 | 1;
#endif
    from(0x88); CR2 |= 1 << 11 | 1 << 12; until(ADDR); (void)SR2;
    while (R(LEFT)) { } CR1 |= STOP; while (SR2 & 2) { } CR2 &= ~(3 << 11);
    read(0xD0, 1, &OUT(7)); R(0x20000844) = SR1;
    CR1 |= START; until(SB); DR = 0x40 << 1; while (!(SR1 & 1 << 10)) { } SR1 = 0; CR1 |= STOP; while (SR2 & 2) { }
    R(0x20000848) = 1;
    for (;;) { }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[32] = {&_estack, Reset_Handler};
"""


@pytest.mark.parametrize("part, core, flags", [
    ("STM32F103C8T6", "cortex-m3", ["-DAPB1=0x4002101C", "-DAHB=0x40021014", "-DDMAON=1", "-DHZ=8000000", "-DLEFT=0x40020084"]),
    ("STM32F411CEU6", "cortex-m4", ["-DAPB1=0x40023840", "-DAHB=0x40023830", "-DDMAON=1<<21", "-DHZ=16000000", "-DLEFT=0x40026014", "-DSTREAM=0"])])
def test_the_first_i2c_reads_one_byte_two_and_more_at_its_speed(tmp_path, renode, part, core, flags):
    """A BME280's calibration by each of the manual's ways of ending a read, and by DMA; a START beside a STOP; an address nobody has. Catches: bytes that come
    before the program says that it wants no more (Renode's model, nine times as fast as 1 MHz), one byte too many asked of the part, a START that is lost."""
    machine(renode, tmp_path, part, built(tmp_path, "i2c", I2C, core, flags))
    for c in renode_chip.load_models([str(renode_chip.MODELS / "BoardmanBme280.cs")], F.renode_exe()):
        renode.cmd(c, 60)
    renode.cmd('machine LoadPlatformDescriptionFromString "bme: I2C.BoardmanBme280 @ i2c1 0x76"', 60)
    renode.cmd('emulation RunFor "0.03"', 60)
    got = b"".join(word(renode, 0x20000800 + i).to_bytes(4, "little") for i in range(0, 64, 4))
    one = got[:6]
    assert len(set(one)) > 3 and got[6:8] == bytes([5, 0x60]), got.hex(" ")
    assert (got[8:10], got[16:22], got[24:27], got[32:38]) == (one[:2], one, one[:3], one), got.hex(" ")
    bits = 1 + 9 + 9 + 1 + 9 + 3 * 9 + 1            # START, address, register, START, address, the bytes, STOP, at 100 kHz
    assert word(renode, 0x20000840) / int(flags[3][5:]) == pytest.approx(bits * 10e-6, rel=0.05), part
    assert (word(renode, 0x20000844), word(renode, 0x20000848)) == (0, 1), part
