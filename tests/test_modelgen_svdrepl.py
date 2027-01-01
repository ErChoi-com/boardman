"""The chip generator's readers see a CMSIS SVD and a Renode .repl the way the files mean them, and its
clean-up steps leave a .repl Renode accepts with every block still named consistently.

modelgen/gen/svdrepl.py builds a chip's Renode model by matching each SVD peripheral to a block of a
chip Renode already models, so a misread file is a wrong model: a derived peripheral with no
registers matches nothing, a block registered at two addresses keeps only one, a Python
peripheral's script read as repl lines grows interrupts it does not have. prune_dangling drops
what names a missing block (Renode rejects the whole file for one), and rename must carry every
reference along. Each test feeds a small file written here, so expectations are read off the
input, not off the generator.
"""
from __future__ import annotations

import sys
from pathlib import Path

GEN = Path(__file__).resolve().parents[1] / "modelgen" / "gen"
if str(GEN) not in sys.path:
    sys.path.insert(0, str(GEN))
import svdrepl as M  # noqa: E402

SVD = """<?xml version="1.0" encoding="utf-8"?>
<device schemaVersion="1.3" xmlns:xs="http://www.w3.org/2001/XMLSchema-instance">
  <name>DEMOCHIP</name>
  <cpu><name>CM4</name><fpuPresent>true</fpuPresent><nvicPrioBits>3</nvicPrioBits></cpu>
  <peripherals>
    <peripheral>
      <name>TIMER0</name>
      <description>Timer 0</description>
      <groupName>TIMER</groupName>
      <baseAddress>0x40008000</baseAddress>
      <addressBlock><offset>0</offset><size>0x1000</size><usage>registers</usage></addressBlock>
      <interrupt><name>TIMER0</name><value>8</value></interrupt>
      <registers>
        <register><name>TASKS_START</name><addressOffset>0x10</addressOffset><size>32</size>
          <fields><field><name>START</name><bitOffset>0</bitOffset><bitWidth>1</bitWidth></field></fields>
        </register>
        <register><name>EVENTS_COMPARE[%s]</name><dim>6</dim><dimIncrement>4</dimIncrement>
          <addressOffset>0x40</addressOffset><size>32</size></register>
        <register><name>INTEN1</name><addressOffset>0x80</addressOffset></register>
        <cluster><name>PSEL</name><addressOffset>0x100</addressOffset>
          <register><name>OUT</name><addressOffset>0x0</addressOffset><size>32</size></register>
          <register><name>IN</name><addressOffset>0x8</addressOffset><size>32</size></register>
        </cluster>
      </registers>
    </peripheral>
    <peripheral derivedFrom="TIMER0">
      <name>TIMER1</name>
      <baseAddress>0x40009000</baseAddress>
      <interrupt><name>TIMER1</name><value>#1001</value></interrupt>
    </peripheral>
    <peripheral><name>NOBASE</name><registers/></peripheral>
  </peripherals>
</device>
"""


def _write(work, name, text):
    p = work / name
    p.write_text(text, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------- SVD
def test_read_svd_inherits_from_derived_from_and_reads_arrays_and_interrupts(work):
    """TIMER1 derivedFrom TIMER0: registers, size, group, description, window and arrays come from
    TIMER0, its base and interrupt are its own (#1001 is binary 9). Catches: a derived peripheral
    read as empty (it then matches no known block), TIMER0's interrupt copied onto TIMER1, a
    dim array counted as one register, cluster contents placed at their own offsets instead of
    inside the cluster, register numbers kept (INTEN1 vs INTEN2 would then never match),
    a peripheral with no base address kept."""
    svd = M.read_svd(_write(work, "chip.svd", SVD))
    assert svd["name"] == "DEMOCHIP" and svd["cpu"] == {"name": "CM4", "fpu": True, "prio": 3}, svd["cpu"]
    assert set(svd["peripherals"]) == {"TIMER0", "TIMER1"}, sorted(svd["peripherals"])
    t0, t1 = svd["peripherals"]["TIMER0"], svd["peripherals"]["TIMER1"]
    regs = {"TASKS_START", "TASKS_START.START", "EVENTS_COMPARE[%S]", "INTEN#", "OUT", "IN"}
    assert t0["regs"] == regs and t1["regs"] == regs, (t0["regs"], t1["regs"])
    assert (t0["base"], t1["base"]) == (0x40008000, 0x40009000)
    assert t0["irqs"] == {"TIMER0": 8} and t1["irqs"] == {"TIMER1": 9}, (t0["irqs"], t1["irqs"])
    for t in (t0, t1):
        assert (t["size"], t["group"], t["desc"]) == (0x1000, "TIMER", "Timer 0"), t
        assert t["arrays"] == {"EVENTS_COMPARE": 6}, t["arrays"]
        # 0x10 .. end of PSEL (0x100 + IN at 0x8 + 4 bytes); the array ends at 0x40 + 5 * 4 + 4 = 0x58
        assert t["window"] == (0x10, 0x10C), t["window"]


def test_read_svd_layout_drops_a_register_prefix_naming_the_block(work):
    """Some SVDs put the block's name or group on every register (I2C1's I2C_CR1, I2C_OAR1): the layout reads
    them as CR#, OAR#, like an SVD that writes CR1, OAR1, so the two are one IP; a register that only starts
    like another name keeps its prefix (TIM2's TIMX_CR1 is not TIM-prefixed by the group I2C). Catches: the
    same I2C block of two SVDs judged another IP (another family's class refused), a prefix cut from any
    register."""
    regs = [C.reg("I2C_CR1", 0), C.reg("I2C_OAR1", 8)]
    plain = [C.reg("CR1", 0), C.reg("OAR1", 8)]
    svd = C.svd_text("DEMO", [{"name": "I2C1", "base": 0x40005400, "regs": regs, "group": "I2C"},
                              {"name": "I2C2", "base": 0x40005800, "regs": plain, "group": "I2C"},
                              {"name": "TIM2", "base": 0x40000000, "regs": [C.reg("I2C_CR1", 0)], "group": "TIM"}])
    p = M.read_svd(_write(work, "pfx.svd", svd))["peripherals"]
    assert p["I2C1"]["layout"] == p["I2C2"]["layout"] == {("CR#", 0), ("OAR#", 8)}, p["I2C1"]["layout"]
    assert p["TIM2"]["layout"] == {("I#C_CR#", 0)}, p["TIM2"]["layout"]


def test_read_svd_drops_xml_namespaces(work):
    """A vendor SVD in a default XML namespace reads like a plain one. Catches: every lookup missing
    because tags read as '{uri}peripheral'."""
    text = SVD.replace('<device schemaVersion="1.3"', '<device xmlns="http://example.com/svd" schemaVersion="1.3"')
    svd = M.read_svd(_write(work, "ns.svd", text))
    assert set(svd["peripherals"]) == {"TIMER0", "TIMER1"} and svd["cpu"]["name"] == "CM4", svd


# ---------------------------------------------------------------------------- repl
BASE_REPL = """nvic: IRQControllers.NVIC @ sysbus 0xE000E000
uart0: UART.PL011 @ sysbus 0x4000_1400   // digit separators
    -> nvic@5
"""
MAIN_REPL = '''using "./sub/base.repl"

uart0:
    baudRate: 115200

twice: Memory.MappedMemory @ { sysbus 0x20000000; sysbus 0x30000000 }
    size: 0x1000

spread: Memory.MappedMemory @ {
        sysbus 0x60000000;
        sysbus 0x70000000
    }
    size: 0x2000

ranged: Timers.Demo @ sysbus <0x4000_3000, +0x400>
    [0-1] -> nvic@[3-4]
    IRQ -> nvic@0x1F | gpioPortA@2

script: Python.PythonPeripheral @ sysbus 0x40004000
    size: 0x100
    script: \'\'\'
if request.IsInit:
    fake: 1
    -> nvic@40
\'\'\'
    -> nvic@7

led: Miscellaneous.LED @ gpioPortA 5
'''


def test_read_repl_follows_relative_using_and_reads_each_registration(work):
    """'./' using lines resolve from the including file; a later entry with no type adds to the
    block from the used file; '@ { sysbus a; sysbus b }' (one line or several) gives both
    addresses; '0x4000_1400' is 0x40001400; a ''' Python script is one property, kept verbatim,
    whose lines are never read as properties or interrupts. Catches: './x' resolved from Renode's
    folder (the base file not read), the base block replaced instead of updated, only the first
    of two registrations kept, '_' in a number misread, a script's lines read as repl lines."""
    (work / "sub").mkdir()
    _write(work, "sub/base.repl", BASE_REPL)
    repl = M.read_repl(_write(work, "main.repl", MAIN_REPL))
    assert set(repl) == {"nvic", "uart0", "twice", "spread", "ranged", "script", "led"}, sorted(repl)
    u = repl["uart0"]
    assert (u["type"], u["addr"], u["irqs"], u["props"]) == ("UART.PL011", 0x40001400, {"": [5]}, {"baudRate": "115200"}), u
    assert (repl["twice"]["addr"], repl["twice"]["addrs"]) == (0x20000000, [0x20000000, 0x30000000]), repl["twice"]
    assert (repl["spread"]["addrs"], repl["spread"]["props"]) == ([0x60000000, 0x70000000], {"size": "0x2000"}), repl["spread"]
    r = repl["ranged"]
    assert (r["addr"], r["size"]) == (0x40003000, 0x400) and "addrs" not in r, r
    assert r["irqs"] == {"[0-1]": [3, 4], "IRQ": [0x1F]} and r["links"] == [("IRQ", "gpioPortA", [2])], r
    s = repl["script"]
    assert set(s["props"]) == {"size", "script"} and s["irqs"] == {"": [7]}, s
    assert s["props"]["script"] == "'''\nif request.IsInit:\n    fake: 1\n    -> nvic@40\n'''", repr(s["props"]["script"])
    assert repl["led"]["addr"] is None and repl["led"]["at"] == "gpioPortA 5", repl["led"]


# ---------------------------------------------------------------------------- consistency
DANGLING = """using "./base.repl"
uart0: UART.X @ sysbus 0x1000
    -> nvic@5 | gic@3
    dma: dma0
    enabled: true
spi9: SPI.Y @ i2cX 0x10
dev: I2C.Z @ spi9 0x1
py: Python.PythonPeripheral @ sysbus 0x2000
    script: '''
    -> ghost@1
'''
timer: Timers.T @ sysbus 0x3000
    -> ghost@2
    frequency: 1000
"""
PRUNED = """using "./base.repl"
uart0: UART.X @ sysbus 0x1000
    -> nvic@5
    enabled: true
py: Python.PythonPeripheral @ sysbus 0x2000
    script: '''
    -> ghost@1
'''
timer: Timers.T @ sysbus 0x3000
    frequency: 1000
"""


def test_prune_dangling_drops_only_what_names_a_missing_block():
    """With nvic declared elsewhere: the missing target of a '|' list goes and the rest of the line
    stays, a property naming a missing block goes, a literal (true) stays, a block on a missing
    parent goes, and then a block on that block (a second pass), a script's text is never
    touched. Catches: a whole interrupt line lost for one bad target, nvic from the 'using' file
    taken as missing, one pass only (dev left on the dropped spi9), a script edited. A registration '@ { }'
    over several lines whose '}' stands in the first column is part of its block, so what is pruned after it is
    reported under that block. Catches: the '}' line read as a new entry (loadcheck reporting a pruned line
    of block '}')."""
    text, notes = M.prune_dangling(DANGLING, outside={"nvic"})
    assert text == PRUNED, text
    assert len(notes) == 5, notes
    assert any("spi9" in n and "i2cX" in n for n in notes) and any(n.startswith("dev:") for n in notes), notes
    again, more = M.prune_dangling(text, outside={"nvic"})
    assert again == text and more == [], more
    two = "t: Timers.T @ {\n    sysbus 0x1000;\n    sysbus 0x2000\n}\n    -> ghost@2\n    frequency: 1000\n"
    text, notes = M.prune_dangling(two)
    assert notes == ["t: IRQ -> ghost@2 missing"] and "ghost" not in text and text.startswith("t: Timers.T @ {"), notes


def test_rename_carries_every_reference_and_moves_a_taken_name_aside():
    """usart1 -> uart while a block is already called uart: the old uart becomes uart_1, and each
    property and link follows its own block (one step: what named usart1 now names uart, not
    uart_1); a mapping for a block that does not exist is ignored. Catches: two blocks under one
    name, references left on the old name, a reference renamed twice."""
    model = {"peripherals": {
        "usart1": {"props": {"dma": "dma1", "baud": 9600}, "links": [("", "exti", [1])]},
        "uart": {"props": {"peer": "usart1"}, "links": [("IRQ", "dma1", [0, 1])]},
        "dma1": {"props": {"owner": "uart"}, "links": []},
        "exti": {"props": {}, "links": []}}}
    M.rename(model, {"usart1": "uart", "dma1": "dma", "ghost": "x"})
    g = model["peripherals"]
    assert set(g) == {"uart", "uart_1", "dma", "exti"}, sorted(g)
    assert g["uart"]["props"] == {"dma": "dma", "baud": 9600} and g["uart"]["links"] == [("", "exti", [1])], g["uart"]
    assert g["uart_1"]["props"] == {"peer": "uart"} and g["uart_1"]["links"] == [("IRQ", "dma", [0, 1])], g["uart_1"]
    assert g["dma"]["props"] == {"owner": "uart_1"}, g["dma"]


# ============================================================================ generating
import random  # noqa: E402

from quality import properties as P  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _modelgen_chips as C  # noqa: E402

K = C.known


def test_core_of_names_every_cortex_m_and_cannot_judge_an_unknown_one():
    """CMSIS cpu names and Renode's cpuType values name the same cores: CM85, CM35P, CM52, Alif's M55-HE /
    M55-HP (a configuration suffix), CM0PLUS / CM0+ / cortex-m0+, cortex-m4f (the FPU names no other core),
    SecurCores SC000 / SC300 (their M0 / M3); a Cortex-M-class name the table lacks (ARMV81MML, STAR-MC1) or
    CMSIS 'other' cannot be judged; RISC-V, Xtensa and Cortex-A names are not Cortex-M; reading a result again gives it back
    (idempotent). Catches: CM85 / M55-HE taken for 'not a Cortex-M' (pair.py then refuses the right SVD),
    the F of cortex-m4f read as another core, an unknown Armv8-M name taken for another kind of core."""
    want = {"CM85": "cortex-m85", "CM35P": "cortex-m35p", "CM52": "cortex-m52", "M55-HE": "cortex-m55",
            "M55-HP": "cortex-m55", "CM0PLUS": "cortex-m0+", "CM0_PLUS": "cortex-m0+", "CM0+": "cortex-m0+",
            "cortex-m0+": "cortex-m0+", "cortex-m4f": "cortex-m4", '"cortex-m33"': "cortex-m33", "CM4": "cortex-m4",
            "SC000": "cortex-m0", "SC300": "cortex-m3",
            "ARMV81MML": M.UNKNOWN_CORE, "STAR-MC1": M.UNKNOWN_CORE, "other": M.UNKNOWN_CORE,
            "RV32IMAC": None, "Xtensa LX6": None, "CA7": None, "": None, None: None}
    got = {n: M.core_of(n) for n in want}
    assert got == want, {n: (got[n], want[n]) for n in want if got[n] != want[n]}
    P.idempotent(M.core_of, lambda rng: rng.choice(sorted(M.CORES) + ["M55-HE", "cortex-m7", "ARMV8MML", "E31"]),
                 seeds=range(60))


def test_abbreviation_needs_a_gap_so_rtc_is_not_rstc():
    """WDT abbreviates WATCHDOG, RTC is not short for RSTC (one letter apart: another block), a one-letter
    word abbreviates nothing. from_library then gives a SAM RTC no SAM4S_RSTC class, and does once the gap is
    lowered to one letter (catches proves the rule decides it). Catches: the sam4s RTC built as the reset
    controller (Renode rejects rtc registration)."""
    assert M._abbreviates("WDT", "WATCHDOG") and not M._abbreviates("RTC", "RSTC") and not M._abbreviates("W", "WDT")
    cat = {"Miscellaneous.SAM4S_RSTC": {"outputs": [], "ctors": [[]], "bus": True}}

    def check(case):
        with C.patched(M, MIN_ABBREVIATION_GAP=case["gap"]):
            cls, _ = M.from_library("ATSAM4SD16C", "RTC", "RTC", {}, cat)
        assert cls is None, f"RTC took {cls}"
    P.catches(check, lambda rng: {"gap": M.MIN_ABBREVIATION_GAP}, break_it=lambda c: {"gap": 1}, seeds=range(1))


def test_same_family_splits_on_the_family_number_only():
    """IMXRT700 is not an MIMXRT1064 and STM32L0 not an STM32L151 (the family number differs from its first
    digit); NRF52840 / NRF52833 differ in a later digit (siblings), STM32WBA / STM32U5 in a series letter (not
    judged: Renode's ST classes span series), and so do SAMD21 / ATSAMDA1E16B, where only the class goes on
    with a digit (the DA1 is the D21's automotive part). Catches: IMXRT700 classes given to an RT1064, NRF52840
    classes refused to an NRF52833, SAMD21 classes refused to a SAM DA1 for the class's family digit alone."""
    assert not M._same_family("IMXRT700", "MIMXRT1064") and not M._same_family("STM32L0", "STM32L151")
    assert M._same_family("NRF52840", "NRF52833") and M._same_family("STM32WBA", "STM32U5")
    assert M._same_family("SAMD21", "ATSAMDA1E16B")
    assert not M._same_family("ABC", "XYZ")


def _lib(device, stem, cat, known=(), group=None, regs=frozenset(), layout=frozenset(), vocab=None, desc=None, idx=""):
    return M.from_library(device, stem, group or stem, vocab or {}, cat, desc, regs, known, idx, layout)


BUS = {"outputs": [], "ctors": [[]], "bus": True}


def test_from_library_takes_another_familys_class_only_with_the_same_register_layout():
    """An IMXRT700 class for an MIMXRT1064 GPT: refused while its example's (register, offset) layout differs,
    taken when it is the same IP. A catch-all (Miscellaneous) class of another series (STM32L5_RCC for an
    STM32G0 RCC): the same. Catches: IMXRT700_GPT on an RT1064 from the name alone, STM32L5_RCC for any RCC."""
    lay = frozenset({("CR", 0), ("PR", 4), ("SR", 8)})
    other = frozenset({("CR", 0), ("SR", 0x10), ("IR", 0x14)})
    for cls, chip, device, stem in (("Timers.IMXRT700_GPT", "imxrt700", "MIMXRT1064", "GPT"),
                                    ("Miscellaneous.STM32L5_RCC", "stm32l552", "STM32G0C1", "RCC")):
        cat = {cls: BUS}
        regs = frozenset({"CR", "PR", "SR"})
        ex = K(type=cls, chip=chip, layout=other, regs=regs)
        assert _lib(device, stem, cat, [ex], regs=regs, layout=lay) == (None, None), cls
        same = K(type=cls, chip=chip, layout=lay, regs=regs)
        assert _lib(device, stem, cat, [same], regs=regs, layout=lay)[0] == cls, cls


def test_from_library_refuses_a_class_whose_examples_are_another_block():
    """An L552 DMA1 no example matches: STM32_DMAMUX shares the block word's first letters (DMA) but its
    example (an H7 DMAMUX) has none of DMA1's (register, offset) layout, so the DMA-kind class whose example
    looks like DMA1 is taken; with DMAMUX the only class there is, nothing is. A G0 SPI is not built as
    STM32WBA_SPI, another series' class whose example is another SPI. Examples refute only a class named like the
    block: the device vendor's own class named by the block itself (STM32_ADC for an F7 ADC) is the vendor's
    model of that block in every series, and a class matched by kind (SAM_USART, filed under UART, for a SAM4S
    UART: Renode models it in UART-only mode) is not refuted by examples of its other variants, unless another
    class's examples are this block (STMCAN, an F4 bxCAN, beats STM32_FDCAN for an F0 CAN). Catches: DMA1
    built as a DMAMUX (it then needs channel counts the chip does not give and is left out), G0 SPI as a WBA
    SPI, the F7 ADCs left out, the SAM4S UARTs built as another family's SAMD5_UART, an F0 bxCAN as an FDCAN."""
    lay = frozenset({("ISR", 0), ("IFCR", 4), ("CCR1", 8), ("CNDTR1", 0xC)})
    cat = {"Miscellaneous.STM32_DMAMUX": BUS, "DMA.STM32LDMA": BUS, "DMA.STM32G0DMA": BUS}
    mux = K(type="Miscellaneous.STM32_DMAMUX", chip="stm32h7", layout=frozenset({("C0CR", 0), ("CSR", 0x80)}))
    ldma = K(type="DMA.STM32LDMA", chip="stm32l151", layout=lay | {("CMAR1", 0x14)})
    vocab = {"DMA": {"DMA": 3}}
    assert _lib("STM32L552", "DMA", cat, [mux, ldma], layout=lay, vocab=vocab) == ("DMA.STM32LDMA", None)
    assert _lib("STM32L552", "DMA", {"Miscellaneous.STM32_DMAMUX": BUS}, [mux], layout=lay, vocab=vocab) == (None, None)
    spi = K(type="SPI.STM32WBA_SPI", chip="stm32wba52", layout=frozenset({("CR1", 0)} | {(f"R{i}", 0x8 + 4 * i) for i in range(10)}))
    g0 = frozenset({("CR1", 0), ("CR2", 4), ("SR", 8), ("DR", 0xC)})
    assert _lib("STM32G071", "SPI", {"SPI.STM32WBA_SPI": BUS}, [spi], layout=g0, idx="1") == (None, None)
    usart = K(type="UART.SAM_USART", chip="sam_e70", layout=frozenset({("US_CR_USART_MODE", 0), ("US_MR_USART_MODE", 4)}))
    uart = frozenset({("CR", 0), ("MR", 4), ("SR", 0x14)})
    assert _lib("ATSAM4SD16C", "UART", {"UART.SAM_USART": BUS}, [usart], layout=uart, vocab={"UART": {"UART": 2}},
                idx="0") == ("UART.SAM_USART", None)
    bx = frozenset({("MCR", 0), ("MSR", 4), ("TSR", 8)})
    can = {"CAN.STMCAN": BUS, "CAN.STM32_FDCAN": BUS}
    fd = K(type="CAN.STM32_FDCAN", chip="stm32l552", layout=frozenset({("FDCAN_CREL", 0), ("FDCAN_ENDN", 4)}))
    stm = K(type="CAN.STMCAN", chip="stm32f4", layout=bx)
    assert _lib("STM32F0x2", "CAN", can, [fd, stm], layout=bx, vocab={"CAN": {"CAN": 3}}) == ("CAN.STMCAN", None)
    l0 = K(type="Analog.STM32_ADC", chip="stm32l071", layout=frozenset({("ISR", 0), ("IER", 4)}))
    f7 = frozenset({("SR", 0), ("CR1", 4), ("CR2", 8)})
    assert _lib("STM32F7x7", "ADC", {"Analog.STM32_ADC": BUS}, [l0], layout=f7, idx="1") == ("Analog.STM32_ADC", "adc")


def test_from_library_reads_the_block_word_of_a_one_word_class_after_the_device_name():
    """STM32F1GPIOPort has no '_': its block word is what follows the part the device's name spells (STM32F1 of
    STM32F103: GPIOPort), so it names an F103 GPIOA where STM32F1AFIO does not; STM32SPI names a G0 SPI.
    Catches: the F103 GPIO ports left out as ambiguous between AFIO and GPIOPort, a G0 SPI with no class."""
    cat = {"GPIOPort.STM32F1AFIO": BUS, "GPIOPort.STM32F1GPIOPort": BUS}
    vocab = {"GPIO": {"GPIOPort": 3}}
    assert _lib("STM32F103xx", "GPIO", cat, vocab=vocab, idx="A") == ("GPIOPort.STM32F1GPIOPort", "gpioport")
    assert _lib("STM32G071", "SPI", {"SPI.STM32SPI": BUS}, idx="1") == ("SPI.STM32SPI", "spi")


def test_from_library_reads_an_x_in_a_class_family_as_any_character():
    """K6xF is the family written with x for a digit: on an MK64F12 it reads K64F, so K6xF_UART is the chip's own
    UART class; only an x after a digit or capital is a wildcard (Xilinx, Murax keep theirs), and a family the
    device does not spell keeps its letters (K6xF on an STM32F4 stays K6XF and is not the chip's).
    Catches: the K64F's UARTs, MCG, SIM and RNG left out because K6xF shares only K6 with MK64F12 (its board
    then names a missing uart0), a part-number x taken for a wildcard in a vendor name."""
    assert M._instance("K6xF", "MK64F12") == "K64F" and M._instance("LPC43xx", "LPC4357") == "LPC4357"
    assert M._instance("Xilinx", "XC7Z020") == "XILINX" and M._instance("Murax", "MURAX") == "MURAX"
    assert M._instance("K6xF", "STM32F407") == "K6XF" and M._instance("STM32F4", "STM32F407") == "STM32F4"
    cat = {"UART.K6xF_UART": BUS, "UART.NXP_LPUART": BUS}
    assert _lib("MK64F12", "UART", cat, vocab={"UART": {"UART": 2}}, idx="0") == ("UART.K6xF_UART", "uart")
    assert _lib("STM32F407", "UART", {"UART.K6xF_UART": BUS}, idx="4") == (None, None)


def test_from_library_needs_a_plain_bus_registration_and_a_vendor_the_device_names():
    """NXPGPIOPort registers per region (catalogue bus false): never taken from the library, even as the
    vendor's one GPIO class; a vendor token the device does not spell (RenesasRA for R7FA6M5BH) counts when an
    example chip it names shares the device's run (renesas-r7fa2e1a9: R7FA), not for a licensed-IP token on a
    chip it does not name (Synopsys on stm32f746). Catches: GPIO built as NXPGPIOPort '@ sysbus' (Renode
    rejects it), the RA6M5 ICU left out, Synopsys classes offered to any chip that uses one."""
    cat = {"GPIOPort.NXPGPIOPort": dict(BUS, bus=False)}
    assert _lib("MK64F12", "GPIO", cat, vocab={"GPIO": {"GPIOPort": 2}}, idx="A") == (None, None)
    cat = {"IRQControllers.RenesasRA_ICU": BUS}
    ex = K(type="IRQControllers.RenesasRA_GPT", chip="renesas-r7fa2e1a9")
    assert _lib("R7FA6M5BH", "ICU", cat) == (None, None)
    assert _lib("R7FA6M5BH", "ICU", cat, [ex]) == ("IRQControllers.RenesasRA_ICU", None)
    cat = {"Network.Synopsys_EthernetMAC": BUS}
    syn = K(type="Network.Synopsys_EthernetMAC", chip="stm32f746")
    assert _lib("STM32H753", "ETHERNET_MAC", cat, [syn]) == (None, None)


def test_from_library_by_kind_only_when_unambiguous_and_by_initials_last():
    """A class matching only by kind (namespace) is taken when it is the vendor's one such class, refused
    when there are two; with no vendor class at all, licensed IP named by the description's initials
    (Gigabit Ethernet MAC -> CadenceGEM) is taken and named gem. A catch-all namespace names no kind: an RNG
    whose examples are Miscellaneous is not the vendor's one Miscellaneous class (an RCC). Catches: a guess
    among two UARTs, the GEM left out of a SAM E70, an RNG built as the RCC."""
    vocab = {"SERCOM": {"UART": 2}}
    one = {"UART.ATSAM_SERCOM_X": BUS}
    assert _lib("ATSAMD21", "SERCOM", one, vocab=vocab)[0] == "UART.ATSAM_SERCOM_X"
    two = {"UART.ATSAM_A": BUS, "UART.ATSAM_B": BUS}
    assert _lib("ATSAMD21", "SERCOM", two, vocab=vocab) == (None, None)
    rcc = {"Miscellaneous.STM32F4_RCC": BUS}
    assert _lib("STM32F407", "RNG", rcc, vocab={"RNG": {"Miscellaneous": 2}}) == (None, None)
    gem = {"Network.CadenceGEM": BUS}
    assert _lib("ATSAME70Q21", "GMAC", gem, desc="Gigabit Ethernet MAC") == ("Network.CadenceGEM", "gem")


def test_enum_values_only_from_members_the_class_accepts():
    """STM32Series.F4 for an STM32F091 becomes F0 when the class's examples use F0, stays the example's F4
    when they do not (STM32_CRC rejects other series at construction), and takes the longest member the device
    spells (WBA, not W). Catches: E38 'unsupported series' on load (CRC built with series L5)."""
    with C.patched(M, ENUMS={"STM32Series": ["F0", "F4", "L5", "W", "WBA"]}):
        assert M._enum_for("STM32Series.F4", "STM32F091", {"F0", "F4"}) == "STM32Series.F0"
        assert M._enum_for("STM32Series.F4", "STM32L552", {"F0", "F4", "WBA"}) == "STM32Series.F4"
        assert M._enum_for("STM32Series.F4", "STM32WBA52", None) == "STM32Series.WBA"
        assert M._enum_for("Other.X", "STM32F091", None) == "Other.X" and M._enum_for("3", "X", None) == "3"
        ex = [K(type="CRC.STM32_CRC", chip="stm32f0", props={"series": "STM32Series.F0"}),
              K(type="CRC.STM32_CRC", chip="stm32f4", props={"series": "STM32Series.F4"})]
        assert M._props_for(ex[1], ex, "STM32L552") == {"series": "STM32Series.F4"}
        assert M._props_for(ex[1], ex, "STM32F091") == {"series": "STM32Series.F0"}


def test_per_instance_properties_need_two_numbered_examples():
    """portNumber equal to the instance number on PORT1 and PORT2 makes it per-instance: PORT3 gets 0x3; with
    one numbered example it is the example's value (could be chance); lettered instances (PORTA) say nothing.
    Catches: every port numbered like the example, or a coincidence taken for a rule."""
    ex = [K(type="GPIOPort.P", svd_name="PORT1", props={"portNumber": "0x1"}),
          K(type="GPIOPort.P", svd_name="PORT2", props={"portNumber": "0x2"}),
          K(type="GPIOPort.P", svd_name="PORTA", props={"portNumber": "0x7"})]
    assert M._props_for(ex[0], ex, "DEV", "3") == {"portNumber": "0x3"}
    assert M._props_for(ex[0], ex[:1], "DEV", "3") == {"portNumber": "0x1"}


# ---------------------------------------------------------------------------- typed references
def _svd_block(name, base, regs=()):
    return (name, {"base": base, "size": 0x400, "regs": frozenset(regs), "irqs": {}, "arrays": {}, "alt": None, "window": None,
                   "layout": frozenset()})


def _gen(name, typ, base, regs=(), **kw):
    g = {"type": typ, "addr": base, "size": 0x400, "props": {}, "irqs": {}, "from": "t", "links": [],
         "svd": _svd_block(name.upper(), base, regs)}
    g.update(kw)
    return g


ADC = "Analog.STM32_ADC"
MUX = "Miscellaneous.STM32_DMAMUX"


def _adc_example(target_addr=0x40020800):
    return K(type=ADC, chip="stm32l552", props={"dmaPeripheral": "dmamux", "dmaChannel": "5", "referenceVoltage": "3.3"},
             refprops=["dmaPeripheral"], reftypes={"dmaPeripheral": MUX}, refaddrs={"dmaPeripheral": target_addr})


def _adc(base=0x40022000, target="dmamux"):
    return _gen("adc", ADC, base, props={"dmaPeripheral": target, "dmaChannel": "5", "referenceVoltage": "3.3"},
                refprops=["dmaPeripheral"])


def test_reference_kept_when_its_target_has_the_class_the_constructor_takes():
    """adc.dmaPeripheral names dmamux, a block of the STM32_DMAMUX class the examples give it: nothing
    changes and nothing is noted. Catches: a valid reference rewritten or dropped."""
    gen = {"adc": _adc(), "dmamux": _gen("dmamux", MUX, 0x40020800)}
    notes = M._resolve_refs(gen, [_adc_example()], {}, "STM32L552", {})
    assert notes == [] and gen["adc"]["props"]["dmaPeripheral"] == "dmamux" and gen["adc"]["refs"] == {"dmaPeripheral"}


def test_reference_target_retyped_when_its_registers_match_the_wanted_class():
    """rcc.rtcPeripheral needs an STM32F4_RTC; the chip's rtc was matched as STM32L_RTC but its registers are
    an F4 RTC example's: it is rebuilt as STM32F4_RTC, keeping its address, and noted. An RTC whose registers
    share too little with the example (below MIN_SIMILARITY) keeps its class, and the reference goes. Catches:
    E25 on load (the RCC given an RTC of another class), the target rebuilt at the example's address, any RTC
    rebuilt as an F4 one whatever its registers."""
    rcc = K(type="Miscellaneous.STM32F4_RCC", chip="stm32f4", props={"rtcPeripheral": "rtc"}, refprops=["rtcPeripheral"],
            reftypes={"rtcPeripheral": "Timers.STM32F4_RTC"})
    rtc = K(type="Timers.STM32F4_RTC", chip="stm32f4", regs=frozenset({"TR", "DR", "CR", "ISR"}), renode_name="rtc")
    gen = {"rcc": _gen("rcc", rcc["type"], 0x40023800, props={"rtcPeripheral": "rtc"}, refprops=["rtcPeripheral"]),
           "rtc": _gen("rtc", "Timers.STM32L_RTC", 0x40002800, regs={"TR", "DR", "CR", "ISR"}, addr=0x40002810)}
    notes = M._resolve_refs(gen, [rcc, rtc], {}, "STM32F469", {})
    assert gen["rtc"]["type"] == "Timers.STM32F4_RTC" and gen["rtc"]["addr"] == 0x40002810, gen["rtc"]
    assert notes == ["rtc: Timers.STM32L_RTC -> Timers.STM32F4_RTC (rcc.rtcPeripheral takes that class)"], notes
    gen = {"rcc": _gen("rcc", rcc["type"], 0x40023800, props={"rtcPeripheral": "rtc"}, refprops=["rtcPeripheral"]),
           "rtc": _gen("rtc", "Timers.STM32L_RTC", 0x40002800, regs={"TR", "SSR", "WUTR", "BKP#R"})}
    notes = M._resolve_refs(gen, [rcc, rtc], {}, "STM32L151", {})
    assert gen["rtc"]["type"] == "Timers.STM32L_RTC" and "rtcPeripheral" not in gen["rcc"]["props"], gen
    assert notes == ["rcc.rtcPeripheral: rtc; no STM32F4_RTC here, dropped"], notes


def test_reference_retargeted_to_the_chips_one_block_of_the_class():
    """The example's target name (dmamux) is not on this chip, which has one STM32_DMAMUX (dmamux1): the
    reference points there; the same when the platform declares a block of that name of another class (a memory
    called dmamux). Catches: dmaChannel without dmaPeripheral (E38) or a reference to a missing name, a
    reference kept on a platform block of a class the constructor does not take (E25)."""
    for reserved in ({}, {"dmamux": "Memory.MappedMemory"}):
        gen = {"adc": _adc(), "dmamux1": _gen("dmamux1", MUX, 0x40020800)}
        notes = M._resolve_refs(gen, [_adc_example()], {}, "STM32H753", reserved)
        assert gen["adc"]["props"]["dmaPeripheral"] == "dmamux1", (reserved, gen["adc"])
        assert notes == ["adc.dmaPeripheral: dmamux -> dmamux1 (the chip's one STM32_DMAMUX)"], notes


def test_reference_among_several_candidates_by_name_address_then_secure_side():
    """Several blocks of the wanted class: the one named like the examples' target (dma, not bdma), else the
    one at the examples' target address (an H7's dmamux1 at the L552 DMAMUX's 0x40020800, not dmamux2), else
    on a TrustZone chip the one on the referring block's side of the secure alias (sec_adc -> sec_dmamux, adc
    -> dmamux); not on a chip without TrustZone. Catches: the H7 ADCs built without DMA ('no STM32_DMAMUX
    here' while there are two), a secure ADC wired to the non-secure DMAMUX."""
    dma = K(type=ADC, props={"dmaPeripheral": "dma"}, refprops=["dmaPeripheral"], reftypes={"dmaPeripheral": "DMA.STM32DMA"},
            refaddrs={"dmaPeripheral": 0x1000})
    gen = {"adc": _adc(target="dma"), "bdma": _gen("bdma", "DMA.STM32DMA", 0x58025400),
           "dma1": _gen("dma1", "DMA.STM32DMA", 0x40020000)}
    M._resolve_refs(gen, [dma], {}, "D", {})
    assert gen["adc"]["props"]["dmaPeripheral"] == "dma1", gen["adc"]

    gen = {"adc": _adc(), "dmamux1": _gen("dmamux1", MUX, 0x40020800), "dmamux2": _gen("dmamux2", MUX, 0x58025800)}
    notes = M._resolve_refs(gen, [_adc_example()], {}, "STM32H753", {})
    assert gen["adc"]["props"]["dmaPeripheral"] == "dmamux1", notes
    assert "of dmamux1, dmamux2, the one at the examples' target address" in notes[0], notes

    def tz_chip():
        return {"adc": _adc(0x42028000, "mux"), "sec_adc": _adc(0x52028000, "mux"),
                "dmamux": _gen("dmamux", MUX, 0x40020800), "sec_dmamux": _gen("sec_dmamux", MUX, 0x50020800)}
    gen = tz_chip()
    M._resolve_refs(gen, [_adc_example(0x40020C00)], {}, "STM32L552", {}, tz=True)
    assert (gen["adc"]["props"]["dmaPeripheral"], gen["sec_adc"]["props"]["dmaPeripheral"]) == ("dmamux", "sec_dmamux")
    gen = tz_chip()
    notes = M._resolve_refs(gen, [_adc_example(0x40020C00)], {}, "STM32L552", {}, tz=False)
    assert "dmaPeripheral" not in gen["sec_adc"]["props"] and "several STM32_DMAMUX here (dmamux, sec_dmamux)" in notes[1], notes


def test_reference_on_a_trustzone_chip_takes_the_block_on_its_own_side():
    """stm32l552: the examples' target dmamux is on the chip, so adc keeps it; sec_adc, on the secure side, takes
    dmamux's twin at the secure alias (sec_dmamux), and the note says so. With the target missing and the
    chip's DMAMUXes named dmamux1 / sec_dmamux1, sec_dmamux1 answers to its twin's name and the side decides.
    No twin of the target's class on the secure side: the target stays. Catches: a secure ADC wired to the
    non-secure DMAMUX (stm32l552.gen.repl's sec_adc1 had dmaPeripheral: dmamux), sec_dmamux1 passed over for
    not being named like dmamux."""
    def chip(mux="dmamux", twin=True):
        g = {"adc": _adc(0x42028000), "sec_adc": _adc(0x52028000), mux: _gen(mux, MUX, 0x40020800)}
        if twin:
            g["sec_" + mux] = _gen("sec_" + mux, MUX, 0x50020800)
        return g
    gen = chip()
    notes = M._resolve_refs(gen, [_adc_example()], {}, "STM32L552", {}, tz=True)
    assert (gen["adc"]["props"]["dmaPeripheral"], gen["sec_adc"]["props"]["dmaPeripheral"]) == ("dmamux", "sec_dmamux")
    assert notes == ["sec_adc.dmaPeripheral: dmamux -> sec_dmamux (its twin on sec_adc's side of the secure alias)"], notes
    assert gen["sec_adc"]["refs"] == {"dmaPeripheral"}
    gen = chip("dmamux1")
    M._resolve_refs(gen, [_adc_example()], {}, "STM32L552", {}, tz=True)
    assert (gen["adc"]["props"]["dmaPeripheral"], gen["sec_adc"]["props"]["dmaPeripheral"]) == ("dmamux1", "sec_dmamux1")
    gen = chip(twin=False)
    assert M._resolve_refs(gen, [_adc_example()], {}, "STM32L552", {}, tz=True) == []
    assert gen["sec_adc"]["props"]["dmaPeripheral"] == "dmamux"


def test_reference_dropped_with_its_coupled_properties_and_a_note_saying_why():
    """No block of the wanted class: dmaPeripheral goes with dmaChannel (no example has a channel without a
    DMA; Renode rejects one), referenceVoltage stays; the note says there is none. Two that nothing tells
    apart: dropped, the note names both (not 'none here'). Catches: dmaChannel left behind (E38), the
    'no STM32_DMAMUX here' note on a chip that has two."""
    gen = {"adc": _adc()}
    notes = M._resolve_refs(gen, [_adc_example()], {}, "X", {})
    assert gen["adc"]["props"] == {"referenceVoltage": "3.3"} and notes == ["adc.dmaPeripheral: dmamux; no STM32_DMAMUX here, dropped"]
    gen = {"adc": _adc(), "mux_a": _gen("mux_a", MUX, 0x1000), "mux_b": _gen("mux_b", MUX, 0x2000)}
    notes = M._resolve_refs(gen, [_adc_example()], {}, "X", {})
    assert notes == ["adc.dmaPeripheral: dmamux; several STM32_DMAMUX here (mux_a, mux_b), none singled out: dropped"]
    assert gen["adc"]["props"] == {"referenceVoltage": "3.3"}


def test_reference_to_a_block_left_out_later_is_retargeted_or_dropped():
    """A reference that was valid until its target was left out (constructor arguments unknown) moves to the
    chip's other block of the class, else goes with its coupled properties; either way it is noted and
    reported as a change. Catches: a reference to a block the file no longer declares (Renode rejects it)."""
    gen = {"adc": dict(_adc(target="dmamux"), refs={"dmaPeripheral"}), "sec_dmamux": _gen("sec_dmamux", MUX, 0x50020800)}
    notes = []
    assert M._drop_dangling(gen, [_adc_example()], {}, notes)
    assert gen["adc"]["props"]["dmaPeripheral"] == "sec_dmamux" and "dmamux left out -> sec_dmamux" in notes[0], notes
    gen = {"adc": dict(_adc(target="dmamux"), refs={"dmaPeripheral"})}
    notes = []
    assert M._drop_dangling(gen, [_adc_example()], {}, notes) and gen["adc"]["props"] == {"referenceVoltage": "3.3"}
    assert notes == ["adc.dmaPeripheral: dmamux left out; no STM32_DMAMUX here, dropped"] and not gen["adc"]["refs"]
    assert not M._drop_dangling(gen, [_adc_example()], {}, [])


# ---------------------------------------------------------------------------- windows
def _layout(rng):
    """SVD peripherals with word-aligned, disjoint register windows inside their address blocks, some of those
    blocks reaching over a neighbour (as vendor SVDs write them)."""
    n, at, out = rng.randint(2, 6), 0x40000000, {}
    for i in range(n):
        lo = rng.choice([0, 0x10, 0x100, 0x500])
        hi = lo + 4 * rng.randint(1, 0x40)
        out[f"P{i}"] = {"base": at, "size": rng.choice([s for s in (0x400, 0x1000, 0x2000) if s >= hi]), "window": (lo, hi)}
        at += hi + 4 * rng.randint(0, 0x80)
    return out


def test_windows_leave_no_two_blocks_overlapping_and_keep_every_register():
    """For any layout of SVD blocks whose address blocks overlap a neighbour's, the generated blocks keep all
    their registers and no two overlap (Renode refuses overlapping registrations). Catches: a block keeping an
    address block that covers a neighbour (E39), a window cut inside a block's registers."""
    def run(svd):
        gen = {n.lower(): {"addr": p["base"], "size": p["size"], "svd": (n, p)} for n, p in svd.items()}
        M._windows(gen, svd)
        return gen

    def holds(svd, gen):
        boxes = sorted((g["addr"], g["addr"] + g["size"], n) for n, g in gen.items())
        for (a0, a1, an), (b0, b1, bn) in zip(boxes, boxes[1:]):
            assert a1 <= b0, f"{an} [{a0:#x}, {a1:#x}) overlaps {bn} at {b0:#x}"
        for n, g in gen.items():
            lo, hi = svd[n.upper()]["window"]
            base = svd[n.upper()]["base"]
            assert g["addr"] <= base + lo and base + hi <= g["addr"] + g["size"], f"{n} lost registers"
    P.postcondition(run, _layout, holds, seeds=range(150))


def test_windows_aligned_unless_the_aligned_windows_still_overlap():
    """P0's block (0x1000) covers P1 at +0x300: P0 takes its register window widened to 0x100 (0x500 +0x100), P1
    keeps... its own block, as it overlaps nothing else. SAM4S RSTC 0x400E1400 and RTC 0x400E1460 in 0x200
    blocks: widened windows still overlap, so both take their exact (word) windows. P0 is narrowed the same
    when P1 is left out: its registers' addresses are unimplemented, not P0's. Catches: exact windows where
    aligned ones fit (a register past the SVD's last listed one cut off), aligned windows that overlap, a block
    covering a left-out neighbour's registers (Renode then answers for them as P0)."""
    svd = {"P0": {"base": 0x50000000, "size": 0x1000, "window": (0x500, 0x520)},
           "P1": {"base": 0x50000300, "size": 0x100, "window": (0, 0x40)},
           "RSTC": {"base": 0x400E1400, "size": 0x200, "window": (0, 0x10)},
           "RTC": {"base": 0x400E1460, "size": 0x200, "window": (0, 0x30)}}
    gen = {n.lower(): {"addr": p["base"], "size": p["size"], "svd": (n, p)} for n, p in svd.items()}
    M._windows(gen, svd)
    got = {n: (g["addr"], g["size"]) for n, g in gen.items()}
    assert got == {"p0": (0x50000500, 0x100), "p1": (0x50000300, 0x100), "rstc": (0x400E1400, 0x10),
                   "rtc": (0x400E1460, 0x30)}, {n: (hex(a), hex(s)) for n, (a, s) in got.items()}
    gen = {"p0": {"addr": 0x50000000, "size": 0x1000, "svd": ("P0", svd["P0"])}}     # P1 left out
    M._windows(gen, svd)
    assert (gen["p0"]["addr"], gen["p0"]["size"]) == (0x50000500, 0x100), gen["p0"]


def test_alternate_views_keep_the_kind_with_fewest_other_homes():
    """UART0 and UARTE0 share an address, and UARTE1 is a UARTE too: the UART view stays at UART0's address
    (it has no other home), UARTE0 goes; with equal homes the primary view (no alternatePeripheral) stays.
    Catches: two blocks at one address (E39), a kind of block the chip has dropped entirely."""
    gen = {"uart0": {"addr": 1, "type": "U.UART"}, "uarte0": {"addr": 1, "type": "U.UARTE", "alt": "UART0"},
           "uarte1": {"addr": 2, "type": "U.UARTE"},
           "spi0": {"addr": 3, "type": "S.SPI", "alt": "TWI0"}, "twi0": {"addr": 3, "type": "I.TWI"}}
    assert sorted(M._alternates(gen)) == ["spi0", "uarte0"]


# ---------------------------------------------------------------------------- end to end
def test_generate_builds_a_chip_from_another_chips_examples(work):
    """demo_b from demo_a alone: USART3 (no own example) is a usart like USART1 (name usart3, interrupt 39 by
    role, frequency carried), TIM3 a timer3 on line 29, PWR the PythonPeripheral shim the example was, each
    with its SVD base and register window; a block whose class needs constructor arguments the chip does not
    give (RNG), one with no plain bus registration (GPIO as NXPGPIOPort) and one nothing matches are left
    out, each with its reason; the core part names the SVD's core. Catches: a block silently missing from
    the left-out list, a wrong name or line, the core guessed as cortex-m4 for an M33."""
    R, _, svds = C.demo_family(work)
    gpio = {"name": "GPIOA", "base": 0x48000000, "regs": [C.reg("PDOR", 0), C.reg("PSOR", 4)], "group": "GPIO"}
    rng = {"name": "RNG", "base": 0x50060800, "regs": [C.reg("RNGCR", 0), C.reg("RNGDR", 8)], "group": "RNG"}
    odd = {"name": "ODD", "base": 0x50070000, "regs": [C.reg("Q", 0)]}
    a_svd = C.chip_svd("DEMOA", extra=[gpio, dict(rng, regs=[C.reg("RNGCR", 0), C.reg("RNGDR", 8)])])
    svds["demo_a"].write_text(a_svd, encoding="utf-8")
    a = C.chip_repl() + ("\ngpioPortA: GPIOPort.NXPGPIOPort @ sysbus 0x48000000\n\n"
                         "rng: Miscellaneous.STM32_RNG @ sysbus 0x50060800\n    series: STM32Series.F4\n")
    (R / "platforms/cpus/demo_a.repl").write_text(a, encoding="utf-8")
    svds["demo_b"].write_text(C.chip_svd("DEMOB", timers=(2, 3), usarts=(1, 2, 3), cpu="CM33",
                                         extra=[gpio, rng, odd]), encoding="utf-8")
    known = M.learn([(R / "platforms/cpus/demo_a.repl", svds["demo_a"])])
    cat = dict(C.CATALOGUE, **{"Miscellaneous.STM32_RNG": {"outputs": [], "ctors": [[["series", True]]], "bus": True}})
    with C.patched(M, ENUMS={"STM32Series": ["F4", "L5"]}):
        model, missing = M.generate(svds["demo_b"], known, cat, reserved={"flash": "Memory.MappedMemory"})
    g = model["peripherals"]
    assert set(g) == {"usart1", "usart2", "usart3", "timer2", "timer3", "pwr", "rng"}, sorted(g)
    assert g["usart3"]["irqs"] == {"IRQ": [39]} and g["usart3"]["props"] == {"frequency": "8000000"}, g["usart3"]
    assert g["timer3"]["irqs"] == {"IRQ": [29]} and g["timer3"]["base"] == 0x40000400, g["timer3"]
    assert g["timer3"]["registers"] == (0x40000400, 0x40000430), g["timer3"]["registers"]
    assert g["pwr"]["type"] == "Python.PythonPeripheral" and g["rng"]["props"] == {"series": "STM32Series.F4"}
    assert missing == ["GPIOA (GPIOPort.NXPGPIOPort: no plain bus registration)", "ODD"], missing
    assert 'cpuType: "cortex-m33"' in M.repl_text(model)
    assert M.models(g["timer3"], 0x40000424, known) and not M.models(g["pwr"], 0x40007004, known)
    assert not M.models({"type": "Memory.MappedMemory", "addr": 0}, 0, known)


# ---------------------------------------------------------------------------- interrupt ranges and the rest
def _sp(irqs, base=0x40010400):
    return {"base": base, "size": 0x400, "irqs": irqs, "arrays": {}, "alt": None, "window": None, "regs": frozenset(),
            "layout": frozenset()}


def test_build_wires_an_interrupt_range_by_svd_names_then_role_then_order():
    """An example's '[0-1] -> nvic@[5, 6]' carried to this chip: where the SVD names say which lines share an
    interrupt (EXTI0_1, EXTI2_3, EXTI4_15) one range covers every named line; else each source keeps the
    interrupt of its role (LPTIM1_A -> A), else of its order (the k-th lowest); a range neither fits is not
    wired, and a line no output of the class can take stays unwired. Catches: EXTI lines 2-15 left
    unwired, A and B swapped, a line wired to an output the class lacks (Renode rejects the file)."""
    cat = {"X.Exti": {"outputs": ["IRQ"], "ctors": [], "bus": True}, "X.None": {"outputs": [], "ctors": [], "bus": True}}
    exti = K(type="X.Exti", ranges={"[0-1]": [(5, "EXTI0"), (6, "EXTI1")]})
    g = M._build("EXTI", _sp({"EXTI0_1": 5, "EXTI2_3": 6, "EXTI4_15": 7}), exti, 1.0, [exti], cat, "DEV")
    assert g["irqs"] == {"[0-15]": [5, 5, 6, 6] + [7] * 12}, g["irqs"]
    lp = K(type="X.Exti", ranges={"[0-1]": [(41, "LPTIM1_B"), (40, "LPTIM1_A")]})
    g = M._build("LPTIM1", _sp({"LPTIM1_A": 50, "LPTIM1_B": 51, "LPTIM1_W": 52}), lp, 1.0, [lp], cat, "DEV")
    assert g["irqs"] == {"[0-1]": [51, 50], "IRQ": [52]}, g["irqs"]
    anon = K(type="X.None", ranges={"[0-1]": [(41, None), (40, None)]})
    assert M._build("T", _sp({"X": 61, "Y": 60}), anon, 1.0, [anon], cat, "DEV")["irqs"] == {"[0-1]": [61, 60]}
    assert M._build("T", _sp({"X": 60}), anon, 1.0, [anon], cat, "DEV")["irqs"] == {}


def test_generate_places_memories_counts_arrays_and_leaves_out_what_it_cannot_build(work):
    """demo_b from demo_a: QSPI's memory window, a memory block its example names, is placed at the same
    distance from the new QSPI; a constructor's numberOfEvents is the size of the SVD's EVENTS array, and a
    required argument named like a block the model has (nvic) is linked to it; a block
    whose class needs an argument nothing gives (CNTR's clockSource) is left out with that reason, and the
    timer's link to it is dropped with a note, and USER, whose required counter was CNTR, loses that reference
    and then is left out too (repeated until nothing dangles), as is WATCH, whose required argument cntr was
    linked to CNTR by name before CNTR went; a memory the example's flash controller names
    (flash) is not placed again when the platform has its own: the controller names the platform's; of two SVD
    views of one address (USART2 / UARTE2) one block is kept and the other is listed as an alternate view.
    Catches: a QSPI with no memory, numberOfEvents missing (the block then left out), a link to a block that is
    not there (Renode rejects the file), a block kept without a required argument (E38) or with one naming a
    block that is gone (WATCH's cntr), a second flash over
    the platform's (stm32l151's E39), two blocks at one address."""
    R, _, svds = C.demo_family(work)
    qspi = {"name": "QUADSPI", "base": 0x50080000, "regs": [C.reg("QCR", 0), C.reg("QSR", 8)], "group": "QUADSPI"}
    egu = {"name": "EGU0", "base": 0x50085000, "regs": [C.reg("TASKS_TRIGGER", 0, dim=4), C.reg("EVENTS_TRIGGERED", 0x100, dim=6)]}
    cntr = {"name": "CNTR", "base": 0x50090000, "regs": [C.reg("CNT", 0), C.reg("LOAD", 4)]}
    user = {"name": "USER", "base": 0x500A0000, "regs": [C.reg("UCR", 0), C.reg("USR", 4)]}
    watch = {"name": "WATCH", "base": 0x500B0000, "regs": [C.reg("WCR", 0), C.reg("WSR", 4)]}
    flash = {"name": "FLASH", "base": 0x40022000, "regs": [C.reg("FKEYR", 4), C.reg("FSR", 0xC)]}
    svds["demo_a"].write_text(C.chip_svd("DEMOA", extra=[qspi, egu, cntr, user, flash, watch]), encoding="utf-8")
    a = C.chip_repl().replace("    -> nvic@28", "    -> nvic@28\n    UpdateInterrupt -> cntr@0")
    a += ("\nqspi: SPI.Demo_QSPI @ sysbus 0x50080000\n    memory: qspiMem\n\nqspiMem: Memory.MappedMemory @ sysbus 0x90000000\n"
          "    size: 0x1000\n\negu0: Miscellaneous.Demo_EGU @ sysbus 0x50085000\n    numberOfEvents: 6\n\n"
          "cntr: Timers.Demo_Counter @ sysbus 0x50090000\n\nuser: Timers.Demo_User @ sysbus 0x500A0000\n    counter: cntr\n\n"
          "flashCtrl: MTD.Demo_FlashCtrl @ sysbus 0x40022000\n    flash: flash\n\nwatch: Timers.Demo_Watch @ sysbus 0x500B0000\n")
    (R / "platforms/cpus/demo_a.repl").write_text(a, encoding="utf-8")
    uarte = {"name": "UARTE2", "base": 0x40004800, "derived": "USART1", "irqs": {"USART2": 38}}
    egu2 = dict(egu, name="EGU1", base=0x50086000, regs=[C.reg("TASKS_TRIGGER", 0, dim=4), C.reg("EVENTS_TRIGGERED", 0x100, dim=8)])
    svds["demo_b"].write_text(C.chip_svd("DEMOB", timers=(2, 3), usarts=(1, 2, 3),
                                         extra=[dict(qspi, base=0x50088000), egu2, cntr, uarte, user, flash, watch]),
                              encoding="utf-8")
    known = M.learn([(R / "platforms/cpus/demo_a.repl", svds["demo_a"])])
    for k in known:
        if k["type"] == "Miscellaneous.Demo_EGU":
            k["props"] = {}                      # as if no example set it: the SVD's array gives it
    cat = dict(C.CATALOGUE, **{"SPI.Demo_QSPI": {"outputs": [], "ctors": [[["memory", True]]], "bus": True},
                                "Miscellaneous.Demo_EGU": {"outputs": [], "ctors": [[["numberOfEvents", True], ["nvic", True]]], "bus": True},
                                "Timers.Demo_Counter": {"outputs": [], "ctors": [[["clockSource", True]]], "bus": True},
                                "Timers.Demo_User": {"outputs": [], "ctors": [[["counter", True]]], "bus": True},
                                "Timers.Demo_Watch": {"outputs": [], "ctors": [[["cntr", True]]], "bus": True}})
    model, missing = M.generate(svds["demo_b"], known, cat, reserved={"flash": "Memory.MappedMemory"})
    g = model["peripherals"]
    assert g["quadspi"]["props"] == {"memory": "qspiMem"}, g["quadspi"]
    assert (g["qspiMem"]["type"], g["qspiMem"]["addr"], g["qspiMem"]["props"]) == ("Memory.MappedMemory", 0x90008000, {"size": "0x1000"}), g["qspiMem"]
    assert g["egu1"]["props"] == {"numberOfEvents": 8, "nvic": "nvic"}, g["egu1"]
    assert "cntr (Timers.Demo_Counter: constructor arguments unknown)" in missing, missing
    assert sum("alternate view" in m for m in missing) == 1 and ("usart2" in g) != ("uarte2" in g), (missing, sorted(g))
    assert "timer2: UpdateInterrupt -> cntr left out, link dropped" in model["notes"], model["notes"]
    assert all(t != "cntr" for b in g.values() for _, t, _ in b["links"])
    assert "user (Timers.Demo_User: constructor arguments unknown)" in missing, missing
    assert "user.counter: cntr left out; no Demo_Counter here, dropped" in model["notes"], model["notes"]
    assert "watch (Timers.Demo_Watch: constructor arguments unknown)" in missing and "watch" not in g, missing
    assert "watch.cntr: cntr left out; no cntr here, dropped" in model["notes"], model["notes"]
    ctrl = [b for b in g.values() if b["type"] == "MTD.Demo_FlashCtrl"]
    assert "flash" not in g and len(ctrl) == 1 and ctrl[0]["props"] == {"flash": "flash"}, (sorted(g), ctrl)


def test_small_readers_registration_forms_entries_and_names():
    """A BusPointRegistration's address is read, one with no address adds none; an entry before any header (an
    indented first line) is its own entry; a renamed block's old name steps aside past names already taken
    (uart_1 taken: uart_2); a property that is no number is no instance number. Catches: a point registration
    taken for no address, a first indented line lost, two blocks called uart_1, a crash on a string value.
    A '../' using line resolves from the including file, as './' does (a board's '../cpus/x.repl'). Catches:
    '../x' read from Renode's folder (the chip a board builds on not read)."""
    board = Path("R/platforms/boards/b.repl")
    assert M.resolve_using("../cpus/x.repl", board, Path("R")) == Path("R/platforms/boards/../cpus/x.repl")
    assert M.resolve_using("platforms/cpus/x.repl", board, Path("R")) == Path("R/platforms/cpus/x.repl")
    assert M._bus_addresses("sysbus new Bus.BusPointRegistration { address: 0x4000_0000; cpu: cpu0 }") == [(0x40000000, None)]
    assert M._bus_addresses("sysbus new Bus.BusMultiRegistration { size: 0x10 }") == []
    assert M._blocks("  stray\nuart: UART.X @ sysbus 0x1") == [["  stray"], ["uart: UART.X @ sysbus 0x1"]]
    model = {"peripherals": {"usart1": {"props": {}, "links": []}, "uart": {"props": {}, "links": []},
                             "uart_1": {"props": {}, "links": []}}}
    M.rename(model, {"usart1": "uart"})
    assert set(model["peripherals"]) == {"uart", "uart_1", "uart_2"}, sorted(model["peripherals"])
    ex = [K(type="P", svd_name=f"PORT{i}", props={"portNumber": str(i), "label": '"p"'}) for i in (1, 2)]
    assert M._props_for(ex[0], ex, "DEV", "3")["portNumber"] == "3"


# ============================================================================ interrupt wiring
def test_interrupt_names_give_lines_only_to_peripherals_that_declare_none():
    """A line stays on the peripheral the SVD declares it under; a holder its name names keeps it under its own
    part (TIM1_BRK).  A peripheral that declares no lines gets the lines whose names name it (TIM9 from
    TIM1_BRK_TIM9, TIM2 from L0x3's misplaced TIM2), recorded as guesses; one with lines of its own gets none
    from a name (TIM3 and TIM1 keep what the SVD states: vendor tables, not names, correct those)."""
    names = {"TIM1", "TIM9", "USART3", "USART4", "EXTI", "DMA1", "DMAMUX", "DMA2"}
    assert M.irq_owners("TIM1_BRK_TIM9", names) == [("TIM1", "TIM1_BRK"), ("TIM9", "TIM9")]
    assert M.irq_owners("USART3_4", names) == [("USART3", "USART3"), ("USART4", "USART4")]
    assert M.irq_owners("EXTI4_15", names) == [("EXTI", "EXTI4_15")]
    assert M.irq_owners("DMA1_Channel4_7_DMAMUX_DMA2_Channel1_5", names) == [
        ("DMA1", "DMA1_Channel4_7"), ("DMAMUX", "DMAMUX"), ("DMA2", "DMA2_Channel1_5")]
    assert M.irq_owners("PVD", names) == []
    p = {n: {"irqs": dict(i)} for n, i in {
        "TIM1": {"TIM1_BRK_TIM9": 24}, "TIM9": {}, "TIM2": {}, "TIM3": {"TIM2": 15}, "TIM6": {"TIM3": 16},
        "TIM7": {"TIM6_DAC": 17}, "TIM10": {"TIM1_UP": 25}, "EXTI": {"PVD": 1}}.items()}
    M._own_interrupts(p)
    got = {n: v["irqs"] for n, v in p.items()}
    assert got == {"TIM1": {"TIM1_BRK": 24}, "TIM9": {"TIM9": 24}, "TIM2": {"TIM2": 15},
                   "TIM3": {"TIM2": 15}, "TIM6": {"TIM3": 16}, "TIM7": {"TIM6_DAC": 17},
                   "TIM10": {"TIM1_UP": 25}, "EXTI": {"PVD": 1}}, got
    assert {n: v.get("irq_guess") for n, v in p.items() if v.get("irq_guess")} == {
        "TIM9": {"TIM9": 24}, "TIM2": {"TIM2": 15}}


def test_range_carried_by_role_keeps_the_stream_number():
    """An example's '[0-1] -> nvic@[11, 12]' learned from DMA1_Stream0/1 maps to this DMA2's Stream0/1, not to
    one line for every stream (the role without its number is STREAM for all). Catches: [70] * 8."""
    pattern = [(11, "DMA1_Stream0"), (12, "DMA1_Stream1")]
    assert M._range_targets(pattern, {"DMA2_Stream1": 57, "DMA2_Stream0": 56}, "DMA2") == [56, 57]


def test_numbered_channel_names_wire_the_examples_numbered_outputs():
    """DMA1_Channel1, DMA1_Channel2_3, DMA1_Channel4_7 say which channels share a line: channels 1-7 are the
    example's outputs 0-6 (channels count from 1 unless a channel 0 is named, so DMA2 channels 3-5 are
    outputs 2-4). A one-channel name wins over a shared one (Channel5 over Channel4_5); names not
    all numbered after one word (CAN1_TX, CAN1_RX0, CAN1_RX1) are no channel list. Catches: RX0/RX1 read
    as outputs 0 and 1, channel 5 given the shared line."""
    got = M._indexed_lines({"DMA1_Channel1": 9, "DMA1_Channel2_3": 10, "DMA1_Channel4_7": 11}, "DMA1", 0)
    assert got == {0: 9, 1: 10, 2: 10, 3: 11, 4: 11, 5: 11, 6: 11}, got
    assert M._indexed_lines({"DMA2_Channel4_5": 59, "DMA2_Channel5": 60, "DMA2_Channel3": 58}, "DMA2", 0) == {
        2: 58, 3: 59, 4: 60}
    assert M._indexed_lines({"CAN1_TX": 19, "CAN1_RX0": 20, "CAN1_RX1": 21}, "CAN1", 0) == {}


def test_build_counts_channels_like_the_examples_do():
    """numberOfChannels equals each example's count of numbered outputs, so a block wiring 8 channels gets 8
    (Renode rejects a connection to an output the instance does not have). A count that is not the
    outputs' count (numberOfEvents: 4 with 2 outputs) stays. Catches: an 8-channel DMA built with 7."""
    cat = {"X.Dma": {"outputs": [], "ctors": [], "bus": True}}
    ex = K(type="X.Dma", props={"numberOfChannels": "2", "numberOfEvents": "4"},
           ranges={"[0-1]": [(5, "DMA1_Channel1"), (6, "DMA1_Channel2")]})
    sp = _sp({"DMA1_Channel1": 30, "DMA1_Channel2": 31, "DMA1_Channel3": 32})
    g = M._build("DMA1", sp, ex, 1.0, [ex], cat, "DEV")
    assert g["irqs"] == {"[0-2]": [30, 31, 32]} and g["props"] == {"numberOfChannels": "3", "numberOfEvents": "4"}, g


def test_only_output_is_not_taken_as_the_interrupt():
    """With no example and no output named like the role, a line is left unwired rather than given to a class's
    only output (STM32F4_RCC.Timer9Reset is a reset line to a timer), whatever that output is called; an output
    named IRQ is still taken. Catches: rcc Timer9Reset -> nvic@5."""
    cat = {"X.Rcc": {"outputs": ["Timer9Reset"], "ctors": [], "bus": True},
           "X.Uart": {"outputs": ["Interrupt"], "ctors": [], "bus": True},
           "X.Spi": {"outputs": ["IRQ", "DMARequest"], "ctors": [], "bus": True}}
    assert M._conn(K(type="X.Rcc"), "RCC", [], cat) is None
    assert M._conn(K(type="X.Uart"), "UART", [], cat) is None
    assert M._conn(K(type="X.Spi"), "SPI", [], cat) == "IRQ"


def test_repl_text_says_what_no_source_states():
    """A generated block says which lines only a name gave it, which it left unwired and which counts it copied
    from its example, as comments Renode skips. Catches: a guessed line or a copied count looking sourced."""
    model = {"cpu": {"name": "CM4", "fpu": False, "prio": 3}, "reserved": [], "peripherals": {"tim9": {
        "type": "Timers.X", "addr": 0x40014000, "size": 0x400, "props": {"numberOfChannels": "4"},
        "irqs": {"IRQ": [24]}, "links": [], "guessed": [("TIM9", 24)], "unwired": [("TIM9_CC", 25)],
        "copied": ["numberOfChannels"]}}}
    text = M.repl_text(model, core=False)
    block = text[text.index("// TIM9 (line 24)"):]
    assert "wired from the interrupt's name alone" in block.splitlines()[0]
    assert "// TIM9_CC (line 25): not wired" in block
    assert "// numberOfChannels: the example's value" in block
    assert block.index("tim9: Timers.X @ sysbus") > block.index("// numberOfChannels")
    assert "IRQ -> nvic@24" in block


def test_outputs_an_example_puts_on_one_line_are_all_wired(work):
    """An example driving one line from two outputs (F103 TIM8: Trigger and Commutation on 45) teaches the role
    both: the generated block wires each of them to its own line, as Renode's f4 file does with
    [TriggerInterrupt, CommutationInterrupt] -> nvic@[45, 45]. Catches: only the last output learned wired."""
    R, _, svds = C.demo_family(work)
    a = C.chip_repl().replace("    -> nvic@28\n", "    IRQ -> nvic@28\n    UpdateInterrupt -> nvic@28\n")
    assert "UpdateInterrupt -> nvic@28" in a
    (R / "platforms/cpus/demo_a.repl").write_text(a, encoding="utf-8")
    known = M.learn([(R / "platforms/cpus/demo_a.repl", svds["demo_a"])])
    assert "[IRQ, UpdateInterrupt]" in next(k for k in known if k["renode_name"] == "timer2")["conns"].values()
    model, _ = M.generate(svds["demo_b"], known, C.CATALOGUE, reserved={"flash": "Memory.MappedMemory"})
    t3 = model["peripherals"]["timer3"]
    assert t3["irqs"] == {"[IRQ, UpdateInterrupt]": [29, 29]}, t3["irqs"]
    text = M.repl_text(model, core=False)
    assert "IRQ -> nvicInput29@0" in text and "UpdateInterrupt -> nvicInput29@1" in text, text


def test_read_repl_counts_the_line_behind_a_combiner(work):
    """'[1, 2] -> nvicInput10@[0, 1]' with nvicInput10 a CombinedInput driving nvic@10 means both outputs are
    on line 10 (Renode's g0/l071 DMA); the link is kept. Catches: the shared lines read as no interrupt."""
    f = work / "c.repl"
    f.write_text("dma1: DMA.X @ sysbus 0x40020000\n    0 -> nvic@9\n    [1, 2] -> nvicInput10@[0, 1]\n\n"
                 "nvicInput10: Miscellaneous.CombinedInput @ none\n    numberOfInputs: 2\n    -> nvic@10\n")
    e = M.read_repl(f)["dma1"]
    assert sorted(v for vs in e["irqs"].values() for v in vs) == [9, 10, 10], e["irqs"]
    assert e["links"] == [("[1, 2]", "nvicInput10", [0, 1])], e["links"]


def test_repl_text_ors_outputs_that_share_a_line_through_a_combiner():
    """Two outputs on one NVIC line go through a CombinedInput (one wire each, numberOfInputs counting them),
    named outputs of a range too; a name the platform keeps is not reused; a line one output drives stays
    direct. Catches: '[A, B] -> nvicInput5@[0]' (Renode: arity mismatch), two wires straight to one line."""
    model = {"cpu": {"name": "CM4", "fpu": False, "prio": 3}, "reserved": ["nvicInput7"], "peripherals": {
        "t1": {"type": "X.T", "addr": 0x40000000, "size": 0x400, "props": {},
               "irqs": {"[A, B]": [5, 5], "C": [6]}},
        "u1": {"type": "X.U", "addr": 0x40001000, "size": 0x400, "props": {}, "irqs": {"IRQ": [7]}},
        "u2": {"type": "X.U", "addr": 0x40002000, "size": 0x400, "props": {}, "irqs": {"IRQ": [7]}}}}
    text = M.repl_text(model, core=False)
    assert "nvicInput5: Miscellaneous.CombinedInput @ none\n    numberOfInputs: 2\n    -> nvic@5" in text, text
    assert "    A -> nvicInput5@0\n    B -> nvicInput5@1\n    C -> nvic@6" in text, text
    assert "nvicInput7_gen: Miscellaneous.CombinedInput @ none" in text and "IRQ -> nvicInput7_gen@1" in text, text


def test_numbers_naming_sub_units_are_not_other_peripherals():
    """PWM1_2 is submodule 2 of PWM1 when PWM2 has lines of its own; SAM's TC0 declares channels TC0, TC1, TC2
    (TC1 is a channel there, not the block TC1, which declares TC3-TC5); a bare name is not given to a block
    that keeps lines of its own. Catches: PWM1's submodule lines collapsed into one, the block TC1 or TC3
    given a channel's line."""
    p = {n: {"irqs": dict(i)} for n, i in {
        "PWM1": {"PWM1_0": 102, "PWM1_1": 103, "PWM1_2": 104}, "PWM2": {"PWM2_0": 137, "PWM2_1": 138},
        "TC0": {"TC0": 23, "TC1": 24, "TC2": 25}, "TC1": {"TC3": 26, "TC4": 27}, "TC3": {"TC9": 50}}.items()}
    before = {n: dict(v["irqs"]) for n, v in p.items()}
    M._own_interrupts(p)
    assert {n: v["irqs"] for n, v in p.items()} == before


def test_read_svd_keeps_the_interrupts_as_written(work):
    """read_svd is the SVD as written (validate.py grades files by it); giving lines to the peripherals their
    names name happens in chip_svd. Catches: TIM1_BRK_TIM9 renamed in the file's own reading."""
    f = work / "t.svd"
    f.write_text(C.svd_text("DEV", [{"name": "TIM1", "base": 0x40010000, "irqs": {"TIM1_BRK_TIM9": 24},
                                      "regs": [C.reg("CR1", 0)]},
                                     {"name": "TIM9", "base": 0x40014000, "regs": [C.reg("CR1", 0)]}]))
    assert M.read_svd(f)["peripherals"]["TIM1"]["irqs"] == {"TIM1_BRK_TIM9": 24}
    got = M.chip_svd(f)["peripherals"]
    assert got["TIM1"]["irqs"] == {"TIM1_BRK": 24} and got["TIM9"]["irqs"] == {"TIM9": 24}, got


def test_combiner_keeps_an_outputs_other_lines():
    """IRQ -> nvic@9 | nvic@10 with only line 10 shared keeps its wire to 9 and gets its own input on 10.
    Catches: both wires sent to the combiner's input 0, line 9 lost."""
    model = {"cpu": {"name": "CM4", "fpu": False, "prio": 3}, "peripherals": {
        "a": {"type": "X.A", "addr": 0x40000000, "size": 0x400, "props": {}, "irqs": {"IRQ": [9, 10]}},
        "b": {"type": "X.B", "addr": 0x40001000, "size": 0x400, "props": {}, "irqs": {"IRQ": [10]}}}}
    text = M.repl_text(model, core=False)
    assert "    IRQ -> nvic@9 | nvicInput10@0" in text and "    IRQ -> nvicInput10@1" in text, text


def test_every_output_a_vendor_signal_on_the_line_names_is_wired():
    """ST puts BRK, UP, TRG and COM of F091 TIM1 on line 13: the role's output (Break) and the output each
    other signal names are all wired, once each.  A class default (IRQ) stands for the whole block, so a
    one-line timer gets no per-signal outputs as well.  An output list learned for one set of signals is used
    only for that same set, and a joined key is never matched by name.  Catches: only BreakInterrupt on 13
    (Update, Trigger, Commutation never reach the NVIC); IRQ and UpdateInterrupt both on TIM2's line; F0's
    four-output list put on a line that carries only BRK."""
    cat = {"T": {"outputs": ["IRQ", "BreakInterrupt", "UpdateInterrupt", "TriggerInterrupt",
                             "CommutationInterrupt"]}}
    ex = {"type": "T", "conns": {"BRK": "BreakInterrupt", "UP": "UpdateInterrupt", "TRG": "TriggerInterrupt",
                                 "COM": "CommutationInterrupt", "": "IRQ"}}
    k = {"type": "T", "conns": {}}
    got = M._line_outputs(k, "BRK", ["BRK", "COM", "TRG", "UP"], [ex], cat)
    assert sorted(got) == ["BreakInterrupt", "CommutationInterrupt", "TriggerInterrupt", "UpdateInterrupt"], got
    assert M._line_outputs(k, "", ["CC", "TRG", "UP"], [ex], cat) == ["IRQ"]
    lst = {"type": "T", "conns": {"BRK+COM+TRG+UP": "[TriggerInterrupt, CommutationInterrupt]"}}
    got = M._line_outputs(k, "BRK", ["BRK", "COM", "TRG", "UP"], [lst, ex], cat)
    assert got[0] == "[TriggerInterrupt, CommutationInterrupt]" and sorted(got[1:]) == \
        ["BreakInterrupt", "UpdateInterrupt"], got
    assert M._line_outputs(k, "BRK", ["BRK"], [lst, ex], cat) == ["BreakInterrupt"]
    assert M._line_outputs(k, "XYZ", ["BRK", "CC"], [{"type": "T", "conns": {}}],
                           {"T": {"outputs": ["BreakInterrupt"]}}) == ["BreakInterrupt"]   # BRK names it; no "BRK+CC" fit


# ---------------------------------------------------------------------------- GPIO -> EXTI and measured classes
def test_read_repl_keeps_a_link_to_one_of_a_blocks_inputs(work):
    """'[0-15] -> syscfg#1@[0-15]' (port B into the SYSCFG's port select) is a link to input 1 of syscfg, not
    nothing; a timer's output to a GPIO pin's alternate-function input (gpioPortA#08@01) likewise. Catches:
    the reader dropping every per-port link, so neither the generator nor the score can see them."""
    f = _write(work, "c.repl", "syscfg: Miscellaneous.STM32_SYSCFG @ sysbus 0x40013800\n    [0-15] -> exti@[0-15]\n\n"
               "gpioPortB: GPIOPort.STM32_GPIOPort @ sysbus <0x40020400, +0x400>\n    [0-15] -> syscfg#1@[0-15]\n\n"
               "timer1: Timers.STM32_Timer @ sysbus 0x40010000\n    0 -> gpioPortA#08@01 | nvic@27\n")
    r = M.read_repl(f)
    assert r["gpioPortB"]["links"] == [("[0-15]", "syscfg#1", list(range(16)))], r["gpioPortB"]
    assert r["timer1"]["links"] == [("0", "gpioPortA#08", [1])] and r["timer1"]["irqs"] == {"0": [27]}, r["timer1"]


def test_nearest_passes_over_a_class_shown_not_to_model_this_blocks_registers():
    """Renode's G0 file gives its EXTI STM32F4_EXTI, which logs the G0's EXTICR and IMR offsets as unhandled
    (classprobe.py); STM32WBA_EXTI models them. An EXTI with those registers takes the class that models them
    even when another example's register names are closer; with no measurement, or offsets no class is shown
    to miss, the names decide as before; a measurement from a chip not among the examples (the left-out one)
    does not count; a class replaces the name match only with fewer shown gaps here and more offsets shown read
    than shown missing (an unprobed class is not clean). Catches: the copied class that silently ignores the port select and the
    mask; a barely similar class with no measurement beating a close one with one measured gap."""
    def fields(*offsets, bits=(0, 1, 2)):
        return frozenset((o, b, 1) for o in offsets for b in bits)
    g0 = K(chip="g0", type="I.STM32F4_EXTI", stem="EXTI", regs=frozenset({"IMR#", "RPR#", "EXTICR#", "FPR#"}))
    wba = K(chip="wba", type="I.STM32WBA_EXTI", stem="EXTI", regs=frozenset({"IMR#", "RPR#", "EXTICR#", "SECCFGR#"}))
    regs, offs = frozenset({"IMR#", "RPR#", "EXTICR#", "FPR#"}), fields(0x0C, 0x60, 0x80)
    probe = {"g0": {"exti": {"type": "I.STM32F4_EXTI", "probed": [0, 0x0C, 0x60, 0x80], "unhandled": [0x60, 0x80]}},
             "wba": {"exti": {"type": "I.STM32WBA_EXTI", "probed": [0, 0x0C, 0x60, 0x80], "unhandled": []}}}
    with C.patched(M, PROBE=probe):
        assert M.nearest([g0, wba], "EXTI", regs, "EXTI", offs)[0] is wba
        assert M.nearest([g0, wba], "EXTI", regs, "EXTI", fields(0x0C))[0] is g0
        assert M.nearest([g0, wba], "EXTI", regs, "EXTI")[0] is g0
        g0_only = {"other": probe["g0"], "wba": probe["wba"]}
    with C.patched(M, PROBE=g0_only):
        assert M.nearest([g0, wba], "EXTI", regs, "EXTI", offs)[0] is g0
    with C.patched(M, PROBE={}):
        assert M.nearest([g0, wba], "EXTI", regs, "EXTI", offs)[0] is g0
    far = K(chip="far", type="I.Unmeasured_EXTI", stem="EXTI", regs=frozenset({"IMR#"}))
    with C.patched(M, PROBE={"g0": probe["g0"]}):     # a class never probed there does not count as clean
        assert M.nearest([g0, far], "EXTI", regs, "EXTI", offs)[0] is g0
    narrow = {"g0": {"exti": dict(probe["g0"]["exti"], probed=[0, 0x0C, 0x60], unhandled=[0x60])},
              "wba": {"exti": dict(probe["wba"]["exti"], probed=[0x80, 0x90, 0x94], unhandled=[0x90, 0x94])}}
    with C.patched(M, PROBE=narrow):     # here g0 reads 0x0C, misses 0x60 (net 0); WBA reads 0x80, misses none
        assert M.nearest([g0, wba], "EXTI", regs, "EXTI", offs)[0] is wba    # (its gaps 0x90, 0x94 are not here)
    narrow = dict(narrow, wba={"exti": dict(probe["wba"]["exti"], probed=[0x90], unhandled=[0x90])})
    with C.patched(M, PROBE=narrow):     # WBA shown to read nothing here: net 0, no better than g0's 0
        assert M.nearest([g0, wba], "EXTI", regs, "EXTI", offs)[0] is g0
    h7 = K(chip="h7", type="I.H7_ADC", stem="ADC", regs=frozenset({"ISR", "CR", "SQR#", "PCSEL"}), shape=fields(0x0C, 0x60, 0x80, bits=(8, 9)))
    l5 = K(chip="l5", type="I.L5_ADC", stem="ADC", regs=frozenset({"ISR", "CR", "SQR#", "AWD2CR"}), shape=fields(0x0C, 0x60, 0x80))
    answers = {"h7": {"adc1": {"type": "I.H7_ADC", "probed": [0, 0x0C, 0x60, 0x80], "unhandled": []}},
               "l5": {"adc1": {"type": "I.L5_ADC", "probed": [0x0C, 0x60, 0x80, 0x84], "unhandled": [0x84]}}}
    with C.patched(M, PROBE=answers):    # an L4's ADC has one register more than the L5's; the H7's has other registers at these offsets
        for theirs, want in ((h7, l5), (dict(h7, shape=l5["shape"]), None)):
            got = M.nearest([theirs, l5], "ADC", l5["regs"], "ADC1", l5["shape"] | fields(0x84))[0]
            assert got is (want or theirs)


def _routing_chip(select_in, sel_type, exti_type="I.STM32F4_EXTI", values=None):
    """gen as generate() has it before port_routing: two ports (A, C) with the class-level link to the EXTI,
    a SYSCFG, an EXTI; the port select register (EXTICR#) in select_in."""
    def blk(sn, stem, typ, regs=(), links=()):
        sp = {"regs": frozenset(regs), "select_values": values if "EXTICR#" in regs else None}
        return {"type": typ, "stem": stem, "svd": (sn, sp), "links": list(links), "props": {}, "irqs": {}}
    sel_regs = ("EXTICR#",)
    gen = {"gpioPortA": blk("GPIOA", "GPIO", "G.STM32_GPIOPort", links=[("[0-15]", "exti", list(range(16)))]),
           "gpioPortC": blk("GPIOC", "GPIO", "G.STM32_GPIOPort", links=[("[0-15]", "exti", list(range(16)))]),
           "syscfg": blk("SYSCFG", "SYSCFG", sel_type, sel_regs if select_in == "syscfg" else (),
                         links=[("[0-15]", "exti", list(range(16)))]),
           "exti": blk("EXTI", "EXTI", exti_type, sel_regs if select_in == "exti" else ())}
    known = [K(chip="f7", type="M.STM32_SYSCFG", renode_name="syscfg", port_inputs=True,
               links=[("[0-15]", "EXTI", list(range(16)))]),
             K(chip="wba", type="I.STM32WBA_EXTI", renode_name="exti", port_inputs=True),
             K(chip="g0", type="I.STM32F4_EXTI", renode_name="exti", receives=True)]
    return gen, known


def test_ports_go_to_the_block_holding_the_port_select_when_its_class_takes_one_input_per_port():
    """F4/G4: EXTICR in SYSCFG, whose class takes per-port inputs in Renode's files: port A -> syscfg#0, port C
    -> syscfg#2 (the letter's place, said to be unsourced when the SVD lists no values), SYSCFG -> EXTI kept.
    C0/WBA: EXTICR in the EXTI (STM32WBA_EXTI): ports -> exti#k, the SVD's own values (0 and 2 for ports A and
    C; C011's list 0..3, 5 for A..D, F) confirming the numbers, and the SYSCFG, which here has no port select, loses its link to the EXTI. Catches: every
    port wired onto the same EXTI lines (PA1 and PB1 both firing line 1), a SYSCFG route to an EXTI class
    that takes no plain wire (Renode refuses the file)."""
    gen, known = _routing_chip("syscfg", "M.STM32_SYSCFG")
    notes = M.port_routing(gen, {}, known)
    assert gen["gpioPortA"]["links"] == [("[0-15]", "syscfg#0", list(range(16)))], gen["gpioPortA"]["links"]
    assert gen["gpioPortC"]["links"] == [("[0-15]", "syscfg#2", list(range(16)))], gen["gpioPortC"]["links"]
    assert gen["syscfg"]["links"] == [("[0-15]", "exti", list(range(16)))], gen["syscfg"]["links"]
    assert any("no table states it" in n for n in notes), notes
    gen, known = _routing_chip("exti", "M.STM32_SYSCFG", "I.STM32WBA_EXTI", values=[0, 2])
    notes = M.port_routing(gen, {}, known)
    assert gen["gpioPortC"]["links"] == [("[0-15]", "exti#2", list(range(16)))], gen["gpioPortC"]["links"]
    assert gen["syscfg"]["links"] == [], gen["syscfg"]["links"]
    assert any("the SVD's values" in n for n in notes) and any("syscfg: link to exti dropped" in n for n in notes)


def test_ports_go_straight_to_the_exti_when_the_port_select_class_takes_no_port_input():
    """EXTICR in an EXTI whose class has no per-port input (STM32F4_EXTI on a G0): every port onto the EXTI
    lines, as before, and said so: the class models no port selection. An EXTI class that takes neither
    per-port inputs nor a plain wire gets no link at all (Renode refuses a file that gives it one), said so.
    On a TrustZone chip the EXTI's own EXTICR is the port select, not its secure twin's. Catches: the
    fallback wiring a class Renode cannot connect, two EXTICR blocks leaving the ports unrouted."""
    gen, known = _routing_chip("exti", "M.STM32_SYSCFG", "I.STM32F4_EXTI")
    notes = M.port_routing(gen, {}, known)
    assert gen["gpioPortC"]["links"] == [("[0-15]", "exti", list(range(16)))], gen["gpioPortC"]["links"]
    assert sum("every port on the same lines" in n for n in notes) == 2, notes
    gen, known = _routing_chip("syscfg", "M.Plain_SYSCFG", "I.Other_EXTI")
    notes = M.port_routing(gen, {}, known)
    assert gen["gpioPortC"]["links"] == [] and sum("takes no plain wire" in n for n in notes) == 2, notes
    gen, known = _routing_chip("exti", "M.STM32_SYSCFG", "I.STM32WBA_EXTI", values=[0, 2])
    gen["sec_exti"] = dict(gen["exti"], stem="SEC_EXTI", svd=("SEC_EXTI", gen["exti"]["svd"][1]))
    M.port_routing(gen, {}, known)
    assert gen["gpioPortC"]["links"] == [("[0-15]", "exti#2", list(range(16)))], gen["gpioPortC"]["links"]


def _exti_svd(work, bank2=False, imr_lines=20, emr_at=0x84):
    """A C0/G0-layout EXTI (RM0490, RM0444): RTSR1 0x00 .. FPR1 0x10, EXTICR1-4 0x60, IMR1 0x80, EMR1 0x84."""
    rt = [f"RT{i}" for i in range(16)]
    regs = [C.reg("RTSR1", 0, rt), C.reg("FTSR1", 4, rt), C.reg("SWIER1", 8, rt), C.reg("RPR1", 0xC, rt),
            C.reg("FPR1", 0x10, rt), *[C.reg(f"EXTICR{i + 1}", 0x60 + 4 * i, ["EXTI0"]) for i in range(4)],
            C.reg("IMR1", 0x80, [f"IM{i}" for i in range(imr_lines)]), C.reg("EMR1", emr_at, ["EM0"])]
    if bank2:
        regs += [C.reg(n, 0x20 + 4 * i, ["X0", "X1"]) for i, n in enumerate(("RTSR2", "FTSR2", "SWIER2", "RPR2", "FPR2"))]
        regs += [C.reg("IMR2", 0x90, ["IM32", "IM33", "IM34"]), C.reg("EMR2", 0x94, ["EM32"])]
    f = _write(work, f"e{int(bank2)}_{imr_lines}_{emr_at}.svd", C.svd_text("DEMO", [{"name": "EXTI", "base": 0x40021800, "regs": regs}]))
    return M.read_svd(f)["peripherals"]["EXTI"]


def test_own_exti_takes_its_lines_from_the_svd(work):
    """An EXTI of the C0/G0 layout gets our BoardmanExtiG0 (Renode has no class that files edges, clears
    pending bits and masks as RM0490 says), its lines from the SVD's RT and IM fields, a second bank where the
    SVD lists one in that layout; the F4 layout, or a second bank laid out otherwise, does not fit. Catches: a
    C0 shipped with Renode's STM32WBA_EXTI (a button counted twice), lines invented, an F4 EXTI swapped."""
    sp = _exti_svd(work)
    assert M._g0_exti(sp) == {"configurableLines1": "0xFFFF", "lines1": "0xFFFFF"}
    assert M._g0_exti(_exti_svd(work, emr_at=0x80)) == M._g0_exti(sp)   # G071's SVD puts EMR1 at IMR1's offset
    # ... and there the reset value and lines are IMR1's (0xFFF80000), not EMR1's (0) read last at 0x80
    g071 = _exti_svd(work, emr_at=0x80)
    g071 = dict(g071, reset_at={0x80: 0}, named=dict(g071["named"], IMR1=dict(g071["named"]["IMR1"], reset=0xFFF80000),
                                                     EMR1=dict(g071["named"]["EMR1"], reset=0)))
    assert M._g0_exti(g071)["mask1Reset"] == "0xFFF80000" and M._g0_exti(g071)["lines1"] == "0xFFFFF"
    b2 = _exti_svd(work, bank2=True)                # IMR2's reset by name too, where EMR2 shares or follows it
    b2 = dict(b2, reset_at={0x90: 0}, named=dict(b2["named"], IMR2=dict(b2["named"]["IMR2"], reset=0xFFFFFFFF)))
    assert M._g0_exti(b2)["mask2Reset"] == "0xFFFFFFFF"
    assert M._g0_exti(_exti_svd(work, bank2=True)) == {
        "configurableLines1": "0xFFFF", "lines1": "0xFFFFF", "configurableLines2": "0x3", "bank2Offset": "0x20",
        "lines2": "0x7", "mask2Offset": "0x90"}
    f4 = _write(work, "f4.svd", C.svd_text("DEMO", [{"name": "EXTI", "base": 0x40013C00, "regs": [
        C.reg(n, 4 * i, ["X0"]) for i, n in enumerate(("IMR", "EMR", "RTSR", "FTSR", "SWIER", "PR"))]}]))
    assert M._g0_exti(M.read_svd(f4)["peripherals"]["EXTI"]) is None
    assert M._g0_exti(dict(sp, reset_at={0x80: 0xFFF80000}))["mask1Reset"] == "0xFFF80000"   # C0's IMR1 at reset
    no_select = dict(sp, layout=frozenset(x for x in sp["layout"] if x[0] != "EXTICR#"))   # port select elsewhere
    assert M._g0_exti(no_select) is None
    odd = dict(sp, layout=sp["layout"] | {("RTSR#", 0x20)})            # RTSR2 with no FTSR2 .. FPR2 after it
    assert M._g0_exti(odd) is None
    gen = {"exti": {"type": "IRQControllers.STM32WBA_EXTI", "props": {"numberOfOutputLines": "34"}, "addr": 0x40021800,
                    "size": 0x400, "irqs": {"0": [5], "19": [6], "25": [7]}, "svd": ("EXTI", sp),
                    "copied": ["numberOfOutputLines"], "from": "wba:exti (0.66)", "stem": "EXTI"},
           "rtc": {"type": "Timers.STM32F4_RTC", "props": {}, "addr": 0x40002800, "size": 0x400, "irqs": {},
                   "links": [("AlarmIRQ", "exti", [19, 40])], "from": "g0:rtc (0.9)", "stem": "RTC"}}
    notes = M.own_models(gen, {})
    e = gen["exti"]
    assert e["type"] == "IRQControllers.BoardmanExtiG0" and e["props"] == M._g0_exti(sp)
    assert e["copied"] == [] and e["irqs"] == {"0": [5], "19": [6]}, e        # line 25: no IM25 in the SVD
    assert any("lines [25]" in n for n in notes), notes
    notes = M.line_wires(gen)
    assert gen["rtc"]["links"] == [("AlarmIRQ", "exti", [19])] and any("[40] dropped" in n for n in notes), notes
    for p in gen.values():
        p.pop("svd", None)
    text = M.repl_text({"cpu": {"name": "CM0+", "fpu": False, "prio": 2}, "peripherals": gen, "reserved": []}, core=False)
    assert text.splitlines()[0] == "// needs: kicad_mcp/data/renode/BoardmanExtiG0.cs"
    assert "// AlarmIRQ -> exti@19: the example's EXTI line, from g0:rtc" in text
    r = _write(work, "x.repl", text)
    assert M.needs(r) == [M.MODELS / "BoardmanExtiG0.cs"] and M.needs(r)[0].exists()


def test_own_gpdma_takes_its_channels_and_interrupts_from_the_svd(work):
    """A GPDMA of the H5/U5 layout gets our BoardmanGpdma (Renode's copies a block without waiting for the
    peripheral), a channel per control register, and channel k's interrupt on output k, under either name ST
    uses; a DMA laid out otherwise does not fit. Catches: the interrupts left off, so firmware waits forever."""
    regs = [C.reg("SECCFGR", 0), C.reg("PRIVCFGR", 4), C.reg("MISR", 0x0C)]
    regs += [C.reg(f"C{k}{n}", o + 0x80 * k) for k in range(2) for n, o in (
        ("LBAR", 0x50), ("FCR", 0x5C), ("SR", 0x60), ("CR", 0x64), ("TR1", 0x90), ("TR2", 0x94), ("BR1", 0x98),
        ("SAR", 0x9C), ("DAR", 0xA0), ("LLR", 0xCC))]
    f = _write(work, "gp.svd", C.svd_text("DEMO", [{"name": "GPDMA1", "base": 0x40020000, "regs": regs,
                                                    "irqs": {"GPDMA1_CH0": 27, "GPDMA1_Channel1": 28}}]))
    sp = M.read_svd(f)["peripherals"]["GPDMA1"]
    assert M._gpdma(sp) == {"numberOfChannels": "2"}
    assert M._gpdma(dict(sp, layout=frozenset(x for x in sp["layout"] if x[0] != "MISR"))) is None
    gen = {"gpdma1": {"type": "DMA.STM32WBA55_GPDMA", "props": {}, "addr": 0x40020000, "size": 0x1000, "irqs": {},
                      "svd": ("GPDMA1", sp), "copied": [], "from": "wba:gpdma1 (0.9)", "stem": "GPDMA",
                      "unwired": [("GPDMA1_CH0", 27), ("GPDMA1_Channel1", 28), ("GPDMA1_S", 9)]}}
    M.own_models(gen, {})
    g = gen["gpdma1"]
    assert g["type"] == "DMA.BoardmanGpdma" and g["irqs"] == {"0": [27], "1": [28]}, g
    assert g["unwired"] == [("GPDMA1_S", 9)], g


def test_own_gpdma_is_told_how_to_see_a_transmitter_is_ready(monkeypatch):
    """Renode's USART raises a DMA request on reception only: for its transmit request our GPDMA gets the registers
    that say it is ready. A request some output drives (an I2C's here) needs none. Catches: a send by DMA that
    waits forever, as every one on the H5 did."""
    import dmalinks as D
    monkeypatch.setattr(D, "st_dma", lambda device: {
        0x40013800: {("RX", 0x40020000, 21), ("TX", 0x40020000, 22)}, 0x40005400: {("TX", 0x40020000, 13)}})
    monkeypatch.setattr(D, "st_mux", lambda device: {})
    gen = {"gpdma1": {"type": "DMA.BoardmanGpdma", "addr": 0x40020000, "props": {}},
           "usart1": {"type": "UART.STM32F7_USART", "addr": 0x40013800, "props": {}},
           "i2c1": {"type": "I2C.Demo", "addr": 0x40005400, "props": {}}}
    model = {"signals": {("UART.STM32F7_USART", "ReceiveDmaRequest"): {"RX"}, ("I2C.Demo", "TxDMARequest"): {"TX"}},
             "offset": {}}
    D.links(gen, "DEMO", model)
    assert gen["usart1"]["links"] == [("ReceiveDmaRequest", "gpdma1", [21])], gen
    assert gen["i2c1"]["links"] == [("TxDMARequest", "gpdma1", [13])], gen
    assert gen["gpdma1"]["props"] == {"transmitters": '"22=0x40013800:0x9,0x40013808:0x80,0x4001381c:0x80"'}, gen


def test_learn_keeps_a_link_to_one_of_a_blocks_inputs(work):
    """Renode's F746 file wires its ports to the SYSCFG's per-port inputs (gpioPortB -> syscfg#1): a port
    learned from it links to the SYSCFG, so port_routing can route it. Catches: the link dropped because
    'syscfg#1' is no block's name, so a chip whose ports take F746's as examples got no EXTI wiring at all."""
    svd = _write(work, "d.svd", C.svd_text("DEMO", [
        {"name": "GPIOA", "base": 0x40020000, "regs": [C.reg("MODER", 0, ["M0"]), C.reg("IDR", 0x10, ["I0"])]},
        {"name": "GPIOB", "base": 0x40020400, "derived": "GPIOA"},
        {"name": "SYSCFG", "base": 0x40013800, "regs": [C.reg("EXTICR1", 8, ["EXTI0"])]},
        {"name": "EXTI", "base": 0x40013C00, "regs": [C.reg("IMR", 0, ["MR0"]), C.reg("PR", 0x14, ["PR0"])]}]))
    repl = _write(work, "d.repl", "gpioPortA: GPIOPort.STM32_GPIOPort @ sysbus <0x40020000, +0x400>\n"
                  "    [0-15] -> syscfg#0@[0-15]\n\ngpioPortB: GPIOPort.STM32_GPIOPort @ sysbus <0x40020400, +0x400>\n"
                  "    [0-15] -> syscfg#1@[0-15]\n\nsyscfg: Miscellaneous.STM32_SYSCFG @ sysbus 0x40013800\n"
                  "    [0-15] -> exti@[0-15]\n\nexti: IRQControllers.STM32F4_EXTI @ sysbus 0x40013C00\n"
                  "    numberOfOutputLines: 16\n")
    known = M.learn([(repl, svd)])
    b = next(k for k in known if k["renode_name"] == "gpioPortB")
    assert b["links"] == [("[0-15]", "SYSCFG", list(range(16)))], b["links"]
    assert next(k for k in known if k["renode_name"] == "syscfg")["port_inputs"]


def test_an_example_with_another_layout_than_its_class_teaches_nothing(work):
    """Renode's STM32L552 file gives the L5's I2C the F1's class, which has another register layout (no TIMINGR): a chip with the L5's I2C took that
    class, and no part on its bus answered. The same for a USART with ICR and an SPI with TXDR on the old classes."""
    def chip(name, blocks):
        svd = _write(work, f"{name}.svd", C.svd_text(name.upper(), [{"name": n, "base": 0x40000000 + 0x400 * i, "regs": [C.reg(r, 4 * j, ["F"]) for j, r in enumerate(regs)]}
                                                                    for i, (n, _, regs) in enumerate(blocks)]))
        return _write(work, f"{name}.repl", "\n".join(f"{n.lower()}: {c} @ sysbus 0x{0x40000000 + 0x400 * i:08X}\n" for i, (n, c, _) in enumerate(blocks))), svd
    new = ("I2C1", ("CR1", "CR2", "TIMINGR", "ISR")), ("USART1", ("CR1", "BRR", "ISR", "ICR")), ("SPI1", ("CR1", "CFG1", "SR", "TXDR"))
    old = "I2C.STM32F1_I2C", "UART.STM32_UART", "SPI.STM32SPI"
    wrong = chip("wrong", [(n, c, regs) for (n, regs), c in zip(new, old)])
    right = chip("right", [(n, "I.New", regs[1:]) for n, regs in new] + [("I2C9", old[0], ("CR1", "CR2", "CCR"))])
    known = M.learn([wrong, right])
    assert [(k["svd_name"], k["type"]) for k in known] == [("I2C1", "I.New"), ("USART1", "I.New"), ("SPI1", "I.New"), ("I2C9", old[0])]


def test_the_block_holding_the_port_select_takes_a_port_select_class(work):
    """F3's SYSCFG_COMP_OPAMP (SYSCFG_EXTICR1 among comparator and op-amp registers) and H7's SYSCFG are too
    unlike the examples by register names, and once fell to a watchdog class that could not be built: their
    ports then went straight to the EXTI. A block holding the port select takes the class of an example that
    holds one (a Renode placeholder memory is no example), and the ports route through it. Catches: the
    port select lost, every port on the same EXTI line."""
    svd = _write(work, "a.svd", C.svd_text("DEMO", [
        {"name": "GPIOA", "base": 0x40020000, "regs": [C.reg("MODER", 0, ["M0"]), C.reg("IDR", 0x10, ["I0"])]},
        {"name": "GPIOB", "base": 0x40020400, "derived": "GPIOA"},
        {"name": "SYSCFG", "base": 0x40013800, "regs": [C.reg("MEMRM", 0, ["M"]), C.reg("EXTICR1", 8, ["EXTI0"])]},
        {"name": "EXTI", "base": 0x40013C00, "regs": [C.reg("IMR", 0, ["MR0"]), C.reg("PR", 0x14, ["PR0"])]}]))
    repl = _write(work, "a.repl", "gpioPortA: GPIOPort.STM32_GPIOPort @ sysbus <0x40020000, +0x400>\n"
                  "    [0-15] -> syscfg#0@[0-15]\n\ngpioPortB: GPIOPort.STM32_GPIOPort @ sysbus <0x40020400, +0x400>\n"
                  "    [0-15] -> syscfg#1@[0-15]\n\nsyscfg: Miscellaneous.STM32_SYSCFG @ sysbus 0x40013800\n"
                  "    [0-15] -> exti@[0-15]\n\nexti: IRQControllers.STM32F4_EXTI @ sysbus 0x40013C00\n"
                  "    numberOfOutputLines: 16\n")
    ph_svd = _write(work, "p.svd", C.svd_text("PH", [{"name": "SYSCFG", "base": 0x40010000, "regs": [
        C.reg("CFGR1", 0, ["A"]), C.reg("EXTICR1", 8, ["EXTI0"]), C.reg("CFGR2", 0x18, ["B"]), C.reg("COMP1_CSR", 0x1C, ["C"])]}]))
    ph = _write(work, "p.repl", "syscfg: Memory.MappedMemory @ sysbus 0x40010000\n    size: 0x400\n")
    known = M.learn([(repl, svd), (ph, ph_svd)])
    f3 = _write(work, "f3.svd", C.svd_text("F3", [
        {"name": "GPIOA", "base": 0x48000000, "regs": [C.reg("MODER", 0, ["M0"]), C.reg("IDR", 0x10, ["I0"])]},
        {"name": "GPIOB", "base": 0x48000400, "derived": "GPIOA"},
        {"name": "SYSCFG_COMP_OPAMP", "base": 0x40010000, "regs": [
            C.reg("SYSCFG_CFGR1", 0, ["A"]), C.reg("SYSCFG_EXTICR1", 8, ["EXTI0"]), C.reg("SYSCFG_CFGR2", 0x18, ["B"]),
            C.reg("COMP1_CSR", 0x1C, ["C"]), C.reg("OPAMP1_CSR", 0x38, ["D"])]},
        {"name": "EXTI", "base": 0x40010400, "regs": [C.reg("IMR", 0, ["MR0"]), C.reg("PR", 0x14, ["PR0"])]}]))
    model, _ = M.generate(f3, known, C.CATALOGUE)
    p = model["peripherals"]
    sel = next(n for n, g in p.items() if g["addr"] == 0x40010000)
    assert p[sel]["type"] == "Miscellaneous.STM32_SYSCFG" and "EXTICR#" in p[sel]["from"], p[sel]
    assert p["gpioPortB"]["links"] == [("[0-15]", f"{sel}#1", list(range(16)))], p["gpioPortB"]
    assert M._selects({"SYSCFG_EXTICR#"}) and M._selects({"EXTICR#"}) and not M._selects({"EXTICRX#"})


def test_an_exti_line_named_by_an_interrupt_is_wired_whatever_block_lists_it():
    """F3's SVD lists EXTI2_TSC (line 8) under TSC, a block left out of the model: EXTI line 2 had no interrupt at
    all. The name says which EXTI line raises it, so the EXTI's output 2 is wired to it and the repl says so;
    lines already wired, ranges included, and names that are not an EXTI line are left alone."""
    gen = {"exti": {"stem": "EXTI", "svd": "EXTI", "irqs": {"[0-1]": [6, 7], "3": [9]}}}
    raw = {"TSC": {"irqs": {"EXTI2_TSC": 8}}, "EXTI": {"irqs": {"EXTI0": 6, "EXTI3": 9, "EXTIFOO": 5}},
           "USART1": {"irqs": {"USART1": 37}}}
    notes = M.named_exti_lines(gen, raw)
    assert gen["exti"]["irqs"] == {"[0-1]": [6, 7], "3": [9], "2": [8]}
    assert len(notes) == 1 and "EXTI2_TSC" in notes[0] and "TSC" in notes[0]
    bare = {"exti": {"stem": "EXTI", "svd": "EXTI", "irqs": {}}}
    assert not M.named_exti_lines(bare, raw) and bare["exti"]["irqs"] == {}   # outputs unknown: none added
    above = {"exti": {"stem": "EXTI", "svd": "EXTI", "irqs": {"0": [6]}}}
    M.named_exti_lines(above, raw)                   # line 3 above the highest wired output: not added
    assert above["exti"]["irqs"] == {"0": [6]}
    own = {"exti": {"stem": "EXTI", "svd": "EXTI", "own": "x.cs", "irqs": {}, "props": {"configurableLines1": "0x3"}}}
    M.named_exti_lines(own, raw)                     # our EXTI without line 2: no wire to a line it lacks
    assert own["exti"]["irqs"] == {"0": [6]}


def _elc(tmp, group, events, groups=False):
    lines = [f"    ELC_EVENT_{n} = (0x{v:03X}), // x" for n, v in events.items()]
    if groups:
        lines.append("    ICU_EVENT_SCI0_RXI_GROUP0 = (0x12), // group0")
    (tmp / f"{group}.h").write_text("\n".join(lines))


def test_ra_interrupt_events_are_this_chips_from_its_event_table(tmp_path, monkeypatch):
    """An RA peripheral's interrupt reaches the ICU as a per-chip event number that no SVD states: the name of
    each output's event is learned from the examples' tables (sci0 ReceiveIRQ: SCI{n}_RXI), and this chip's
    table gives the number. A class shown by one chip only (an RA port's pins) is not trusted; an output
    whose event this chip lacks is not wired; the ICU's event range and IRQ pin count come from the table."""
    monkeypatch.setattr(M, "EVENT_TABLES", tmp_path)
    _elc(tmp_path, "ra2e1", {"SCI0_RXI": 0x71, "SCI0_TXI": 0x72, "ICU_IRQ0": 1, "ICU_IRQ7": 8}, groups=True)
    _elc(tmp_path, "ra6m5", {"SCI0_RXI": 0x180, "SCI0_TXI": 0x181, "SCI1_RXI": 0x18A, "ICU_IRQ0": 1})
    _elc(tmp_path, "ra4m1", {"SCI0_RXI": 0x98, "SCI0_TXI": 0x99, "SCI1_RXI": 0x9E, "ICU_IRQ0": 1, "ICU_IRQ15": 0x10})
    sci, port = "UART.RenesasRA6M5_SCI", "GPIOPort.RenesasRA2_GPIO"
    known = [{"chip": "a", "svd_path": "R7FA2E1A9.svd", "type": sci, "renode_name": "sci0",
              "links": [("ReceiveIRQ", "ICU", [0x71]), ("TransmitIRQ", "ICU", [0x72])]},
             {"chip": "b", "svd_path": "R7FA6M5BH.svd", "type": sci, "renode_name": "sci1",
              "links": [("ReceiveIRQ", "ICU", [0x18A])]},
             {"chip": "b", "svd_path": "R7FA6M5BH.svd", "type": sci, "renode_name": "sci0",
              "links": [("ReceiveIRQ", "ICU", [0x180]), ("TransmitIRQ", "ICU", [0x181])]},
             {"chip": "a", "svd_path": "R7FA2E1A9.svd", "type": port, "renode_name": "port0",
              "links": [("[0-1]", "ICU", [1, 8])]}]
    names = M.event_names(known)
    assert names[(sci, "ICU", "ReceiveIRQ")] == "SCI{n}_RXI" and names[(sci, "ICU", "TransmitIRQ")] == "SCI{n}_TXI"
    assert not any(k[0] == port for k in names)            # one chip only: its pin assignment is its own
    icu = {"stem": "ICU", "props": {"highestEventNumber": "0xA9", "numberOfExternalInterrupts": "8",
                                    "eventToInterruptLink": "EventToInterruptLinkType.RA2"}, "copied": ["highestEventNumber"]}
    gen = {"icu": icu, "sci1": {"type": sci, "links": [("ReceiveIRQ", "icu", [0x77]), ("TransmitIRQ", "icu", [0x78])]},
           "port0": {"type": port, "links": [("[0-1]", "icu", [1, 8])]},
           "sci0": {"type": sci, "links": [("ReceiveIRQ", "icu", [0x71])]}}    # its example linked no TXI
    notes = M.event_links(gen, "R7FA4M1AB.svd", known)
    assert sorted(gen["sci0"]["links"]) == [("ReceiveIRQ", "icu", [0x98]), ("TransmitIRQ", "icu", [0x99])]
    assert any("SCI0_TXI, which the example did not link" in x for x in notes)
    assert gen["sci1"]["links"] == [("ReceiveIRQ", "icu", [0x9E])]     # RA4M1 has no SCI1_TXI: not wired
    assert any("SCI1_TXI" in x for x in notes)
    assert gen["port0"]["links"] == [("[0-1]", "icu", [1, 8])]         # no trusted name: the example's, said so
    assert "[0-1]" in gen["port0"]["copied_events"]
    assert icu["props"] == {"highestEventNumber": "0x9E", "numberOfExternalInterrupts": "16"}   # no groups: default
    assert icu["copied"] == [] and "eventToInterruptLink" in icu["defaulted"]
    assert M.event_links({"x": {"links": []}}, "STM32F4.svd", known) == []   # no table: nothing changes


def test_a_class_naming_contradicted_by_an_example_is_not_trusted(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "EVENT_TABLES", tmp_path)
    _elc(tmp_path, "ra2e1", {"AGT0_INT": 0x11, "AGT0_COMPARE_A": 0x12})
    _elc(tmp_path, "ra6m5", {"AGT0_COMPARE_A": 0x41, "AGT0_INT": 0x40})
    agt = "Timers.RenesasRA_AGT"
    def chips(irq_b):
        return [{"chip": "a", "svd_path": "R7FA2E1A9.svd", "type": agt, "renode_name": "agt0",
                 "links": [("IRQ", "ICU", [0x11]), ("CompareMatchA", "ICU", [0x12])]},
                {"chip": "b", "svd_path": "R7FA6M5BH.svd", "type": agt, "renode_name": "agt0",
                 "links": [("IRQ", "ICU", [irq_b]), ("CompareMatchA", "ICU", [0x41])]}]
    assert M.event_names(chips(0x41)) == {}                    # b's IRQ is a's COMPARE_A: the class disagrees
    assert M.event_names(chips(0x7F)) == {(agt, "ICU", "IRQ"): "AGT{n}_INT",      # a number b's table lacks
                                          (agt, "ICU", "CompareMatchA"): "AGT{n}_COMPARE_A"}   # proves nothing


def test_ra_gpt_channel_counts_come_from_the_svds_instance_names(tmp_path):
    """RenesasRA_GPT numbers its channels in one row, widest first: RA2E1's GPT320 and GPT164..169 make 4
    32-bit slots (channels 1-3 empty) and 6 16-bit channels, as Renode's own file has them."""
    regs = "".join(f"<peripheral><name>{n}</name><baseAddress>0x{0x40078000 + i * 0x100:X}</baseAddress>"
                   f"<registers><register><name>GTCNT</name><addressOffset>0x48</addressOffset></register></registers>"
                   f"</peripheral>" for i, n in enumerate(["GPT320"] + [f"GPT16{k}" for k in range(4, 10)]))
    svd = tmp_path / "x.svd"
    svd.write_text(f"<device><name>X</name><peripherals>{regs}</peripherals></device>")
    gen = {"gpt": {"svd": ("GPT320", {}), "props": {"numberOf32BitChannels": "2", "numberOf16BitChannels": "6"},
                   "copied": ["numberOf32BitChannels", "numberOf16BitChannels"]}}
    M._width_counts(gen, svd)
    assert gen["gpt"]["props"] == {"numberOf32BitChannels": "4", "numberOf16BitChannels": "6"}
    assert gen["gpt"]["copied"] == []


def test_hex_ranges_are_numbered_outputs():
    assert M._range_sources("[0x00-0x03]") == ["0", "1", "2", "3"]
    assert M._numbered("[0x09-0x0A, 12]") == [9, 10, 12] and M._numbered("[TriggerInterrupt]") is None


def test_timer_pin_links_follow_sts_pin_table_as_the_examples_read_it(monkeypatch):
    """Output k of a timer carries the signals each of whose pins the examples list on output k (CH1 and CH1N),
    learned with nothing named; @ is the alternate-function number when the examples' links say so. A chip
    whose links mostly fit no signal of its table (paired with another chip's) teaches nothing."""
    import pinlinks as PL
    T, P = "Timers.STM32_Timer", "GPIOPort.STM32_GPIOPort"
    tables = {
        "A": {0x4000: {"name": "TIM1", "pins": {("A", 8, "CH1"): 1, ("B", 13, "CH1N"): 1, ("A", 9, "CH2"): 1,
                                                 ("A", 12, "ETR"): 1}},
              0x100: {"name": "GPIOA", "pins": {}}, 0x200: {"name": "GPIOB", "pins": {}}},
        "B": {0x4000: {"name": "TIM3", "pins": {("A", 6, "CH1"): 2, ("C", 6, "CH1"): 2, ("A", 7, "CH2"): 2,
                                                 ("D", 2, "ETR"): 2}},
              0x5000: {"name": "TIM1", "pins": {("A", 8, "CH1"): 1, ("C", 9, "CH1N"): 1}},
              0x100: {"name": "GPIOA", "pins": {}}, 0x300: {"name": "GPIOC", "pins": {}}},
        "C": {0x4000: {"name": "TIM3", "pins": {("A", 0, "CH1"): 1}}, 0x100: {"name": "GPIOA", "pins": {}}},
    }
    monkeypatch.setattr(PL, "st_pins", lambda device: tables[device])
    def repl(timer_links, ports):
        R = {"timer": {"type": T, "addr": 0x4000, "links": timer_links}}
        R.update({n: {"type": P, "addr": a, "links": []} for n, a in ports.items()})
        return R
    a = repl([("0", "pa#8", [1]), ("0", "pb#13", [1]), ("0", "pa#12", [1]), ("1", "pa#9", [1])],
             {"pa": 0x100, "pb": 0x200})
    b = repl([("0", "pa#6", [2]), ("0", "pc#6", [2]), ("1", "pa#7", [2])], {"pa": 0x100, "pc": 0x300})
    b["timer1"] = {"type": T, "addr": 0x5000, "links": [("0", "pa#8", [1]), ("0", "pc#9", [1])]}   # CH1N: 2 chips
    a["pa"]["links"], a["pb"]["links"] = [("8", "timer", [0])], [("13", "timer", [0])]     # pin -> timer input
    b["pa"]["links"] = [("6", "timer", [0]), ("8", "timer1", [0])]
    b["pc"]["links"] = [("6", "timer", [0]), ("9", "timer1", [0])]
    c = repl([("0", "pa#5", [9]), ("0", "pa#4", [9])], {"pa": 0x100})      # fits no signal of its table
    m = PL.learn([("a", "A", a), ("b", "B", b), ("c", "C", c)])
    assert m["misfit"] == ["c"]
    assert m["signals"][(T, P, "out", "0")] == {"CH1", "CH1N"}   # ETR: TIM3's PD2 is listed nowhere
    assert m["signals"][(T, P, "out", "1")] == {"CH2"} and m["at"] == {P: "af"}
    gen = {"timer3": {"type": T, "addr": 0x4000, "links": []},
           "gpioPortA": {"type": P, "addr": 0x100, "links": [("[0-15]", "exti", list(range(16)))]},
           "gpioPortC": {"type": P, "addr": 0x300, "links": []}}
    notes = PL.links(gen, "B", m)
    assert sorted(gen["timer3"]["links"]) == [("0", "gpioPortA#6", [2]), ("0", "gpioPortC#6", [2]),
                                              ("1", "gpioPortA#7", [2])]
    assert ("6", "timer3", [0]) in gen["gpioPortA"]["links"] and notes
    model = {"cpu": {"name": "CM4", "fpu": False, "prio": 3}, "reserved": [],
             "peripherals": {n: dict(g, irqs={}, props={}, size=0x400, **{"from": "x"}) for n, g in gen.items()}}
    text = M.repl_text(model, core=False)
    assert "gpioPortA:\n    6 -> timer3@0" in text           # output 6 is in [0-15] too: a second entry
    # a pin ST's table gives no AF number (C5's PA15 TIM2_CH1) is not written: "@None" broke the load
    tables["D"] = {0x4000: {"name": "TIM3", "pins": {("A", 6, "CH1"): 2, ("A", 15, "CH1"): None}},
                   0x100: {"name": "GPIOA", "pins": {}}}
    gen = {"timer3": {"type": T, "addr": 0x4000, "links": []}, "gpioPortA": {"type": P, "addr": 0x100, "links": []}}
    notes = PL.links(gen, "D", m)
    assert gen["timer3"]["links"] == [("0", "gpioPortA#6", [2])], gen["timer3"]
    assert any("PA15 CH1" in x for x in notes), notes


def test_ports_get_no_exti_link_when_the_port_select_block_names_them_in_a_property(work):
    """F1's AFIO (STM32F1AFIO) takes the ports as its gpioPorts property and selects the port itself; Renode's
    F103 file gives the ports no EXTI link. Ours once wired every port straight to the EXTI from another chip's
    template, so PA1 fired line 1 with EXTICR1 giving it to port B (the firmware check on a generated F103)."""
    port = [C.reg("MODER", 0, ["M0"]), C.reg("IDR", 0x10, ["I0"])]
    f1 = _write(work, "f1.svd", C.svd_text("F1", [
        {"name": "GPIOA", "base": 0x40010800, "regs": port}, {"name": "GPIOB", "base": 0x40010C00, "derived": "GPIOA"},
        {"name": "AFIO", "base": 0x40010000, "regs": [C.reg("EVCR", 0, ["A"]), C.reg("EXTICR1", 8, ["EXTI0"])]},
        {"name": "EXTI", "base": 0x40010400, "regs": [C.reg("IMR", 0, ["MR0"]), C.reg("PR", 0x14, ["PR0"])]}]))
    f1_repl = _write(work, "f1.repl", "gpioPortA: GPIOPort.STM32_GPIOPort @ sysbus <0x40010800, +0x400>\n\n"
                     "gpioPortB: GPIOPort.STM32_GPIOPort @ sysbus <0x40010C00, +0x400>\n\n"
                     "afio: Miscellaneous.STM32_SYSCFG @ sysbus 0x40010000\n    gpioPorts: [gpioPortA, gpioPortB]\n"
                     "    [0-15] -> exti@[0-15]\n\nexti: IRQControllers.STM32F4_EXTI @ sysbus 0x40010400\n"
                     "    numberOfOutputLines: 16\n")
    f0 = _write(work, "f0.svd", C.svd_text("F0", [
        {"name": "GPIOA", "base": 0x48000000, "regs": port}, {"name": "GPIOB", "base": 0x48000400, "derived": "GPIOA"},
        {"name": "EXTI", "base": 0x40010400, "regs": [C.reg("IMR", 0, ["MR0"]), C.reg("PR", 0x14, ["PR0"])]}]))
    f0_repl = _write(work, "f0.repl", "gpioPortA: GPIOPort.STM32_GPIOPort @ sysbus <0x48000000, +0x400>\n"
                     "    [0-15] -> exti@[0-15]\n\ngpioPortB: GPIOPort.STM32_GPIOPort @ sysbus <0x48000400, +0x400>\n"
                     "    [0-15] -> exti@[0-15]\n\nexti: IRQControllers.STM32F4_EXTI @ sysbus 0x40010400\n"
                     "    numberOfOutputLines: 16\n")
    known = M.learn([(f1_repl, f1), (f0_repl, f0)])
    model, _ = M.generate(f1, [k for k in known if k["chip"] != "f1"] + [k for k in known if k["chip"] == "f1"
                                                                         and k["stem"] != M.PORT_STEM], C.CATALOGUE)
    p = model["peripherals"]
    afio = next(n for n, g in p.items() if g["addr"] == 0x40010000)
    assert "gpioPortA" in str(p[afio]["props"]), p[afio]
    assert not [l for n in ("gpioPortA", "gpioPortB") for l in p[n].get("links", []) if l[1].startswith(("exti", afio))]
    assert any("selects the port itself" in x for x in model["notes"])


def test_generate_wires_exti_lines_named_by_interrupts(work, monkeypatch):
    """generate() runs named_exti_lines on the chip's SVD (F3's EXTI2_TSC under the left-out TSC): the
    function's own test does not show it is called."""
    seen = []
    monkeypatch.setattr(M, "named_exti_lines", lambda gen, raw: seen.append(sorted(raw)) or ["named-lines-ran"])
    svd = _write(work, "n.svd", C.svd_text("DEMO", [
        {"name": "EXTI", "base": 0x40010400, "regs": [C.reg("IMR", 0, ["MR0"]), C.reg("PR", 0x14, ["PR0"])]},
        {"name": "TSC", "base": 0x40024000, "regs": [C.reg("CR", 0, ["TSCE"])], "irqs": {"EXTI2_TSC": 8}}]))
    repl = _write(work, "n.repl", "exti: IRQControllers.STM32F4_EXTI @ sysbus 0x40010400\n    numberOfOutputLines: 16\n")
    model, _ = M.generate(svd, M.learn([(repl, svd)]), C.CATALOGUE)
    assert seen == [["EXTI", "TSC"]] and "named-lines-ran" in model["notes"]
