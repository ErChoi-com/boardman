"""Tests for what running the chip generator on new microcontrollers needed: RISC-V cores, clones that rename
an IP's registers, ARM's licensed UART, register names with and without the block's prefix, wires into a class
that takes none, load repairs (modelgen/gen/newchip.py) and an SVD built from a reference manual's text
(modelgen/gen/pdfsvd.py). Standard library only; nothing here runs Renode."""
from __future__ import annotations

import sys
from pathlib import Path

GEN = Path(__file__).resolve().parents[1] / "modelgen" / "gen"
if str(GEN) not in sys.path:
    sys.path.insert(0, str(GEN))
import svdrepl as M  # noqa: E402
import newchip as N  # noqa: E402
import pdfsvd as D  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _modelgen_chips as C  # noqa: E402

K = C.known


def test_register_names_match_with_or_without_the_blocks_prefix():
    """ST's own SVDs write ADC_CR, a manual's heading CR; both are one register, so name matching sees one
    name. Only the block's own name (or its group, or its name less the number) is taken off, never another
    block's, a field's part, or a name that would be left empty. Catches: the C0 ADC matched to an L0 ADC
    from the manual's names but to the G0 ADC from ST's SVD."""
    u = M._unprefixed
    assert u("ADC_CR", "ADC") == "CR" and u("ADC_CR.ADEN", "ADC") == "CR.ADEN"
    assert u("TIM#_CR#", "TIM1") == "CR#" and u("TIM#_CR#.CEN", "TIM16") == "CR#.CEN"
    assert u("EXTI_IMR#", "EXTI", "EXTI") == "IMR#" and u("GPIOX_MODER", "GPIOA", "GPIOX") == "MODER"
    assert u("DMA_CCR", "ADC") == "DMA_CCR" and u("ADC_", "ADC") == "ADC_" and u("CR", "ADC") == "CR"


def test_riscv_core_from_the_datasheet_and_no_interrupt_lines_without_a_controller():
    """A datasheet ISA string (RV32EC, RV32IMAC) names Renode's RiscV32 with the extensions every core here has;
    Renode's own spelling passes through. Interrupts have no modelled controller (WCH PFIC, ESP matrix), so the
    lines are left out and counted, never wired to an nvic that is not there. A Cortex-M name keeps NVIC wiring.
    Catches: a RISC-V chip given a CortexM core from a wrong SVD <cpu> (GD32VF103's says CM3), lines to nvic."""
    assert M.riscv_type("RV32EC") == "rv32ec_zicsr_zifencei" and M.riscv_type("RV32IMAC") == "rv32imac_zicsr_zifencei"
    assert M.riscv_type("rv32imc_zicsr") == "rv32imc_zicsr" and M.riscv_type("CM4") is None
    lines, target = M.core_lines({"name": "CM3"}, "RV32IMAC")
    assert target is None and lines[0] == "cpu: CPU.RiscV32 @ sysbus" and "nvic" not in "\n".join(lines)
    model = {"cpu": {"name": "CM3"}, "core": "RV32IMAC",
             "peripherals": {"usart0": {"type": "UART.STM32_UART", "addr": 0x40013800, "size": 0x400, "props": {},
                                        "irqs": {"": [37]}, "links": []}}}
    text = M.repl_text(model)
    assert "nvic" not in text and model["irqs_dropped"] == 1 and "usart0: UART.STM32_UART" in text
    _, target = M.core_lines({"name": "CM0PLUS"})
    assert target == "nvic"


def _shape(*fields):
    return frozenset(fields)


def test_a_clone_with_renamed_registers_is_matched_by_layout_of_the_same_kind():
    """WCH and GigaDevice rename ST's registers (CTLR1 for CR1), so names match nothing; the (offset, bit,
    width) layout still does. Taken when the layouts are alike, or when this block's layout lies inside the
    example's (a port with fewer pins) and the names are of one kind. Not taken across kinds, however much of
    a small block of single bits fits (RP2040's PSM inside an EXTI), nor below MIN_SHAPE_FIELDS.
    Catches: the CH32V003 GPIO left out, a power-state block modelled as an EXTI."""
    port = _shape(*[(0, b, 4) for b in range(0, 32, 4)], *[(8, b, 1) for b in range(16)],
                  *[(0xC, b, 1) for b in range(16)])
    exti = _shape(*[(o, b, 1) for o in (0, 4, 8, 0xC, 0x10) for b in range(20)])
    known = [K(type="GPIOPort.STM32F1GPIOPort", stem="GPIO", shape=port),
             K(type="IRQControllers.STM32F4_EXTI", stem="EXTI", shape=exti)]
    k, s = M.nearest_by_shape(known, port, "GPIO")
    assert k["type"] == "GPIOPort.STM32F1GPIOPort" and s > 0.9
    half = _shape(*[(0, b, 4) for b in range(0, 32, 4)], *[(8, b, 1) for b in range(8)], *[(0xC, b, 1) for b in range(8)])
    assert M.nearest_by_shape(known, half, "GPIO")[0]["stem"] == "GPIO"
    psm = _shape(*[(o, b, 1) for o in (0, 4) for b in range(17)])
    assert M.nearest_by_shape(known, psm, "PSM")[0] is None
    assert M.nearest_by_shape(known, _shape((0, 0, 1), (4, 0, 1)), "GPIO")[0] is None


def test_arm_primecell_ip_is_recognised_by_its_register_names():
    """RP2040's UART is ARM's PL011 under the RP2040's block name: ARM's register names (UARTDR, UARTFR,
    UARTIBRD...) pick UART.PL011 when Renode has it; a block missing one of them does not. Catches: the RP2040
    model with no UART."""
    cat = {"UART.PL011": {"outputs": ["IRQ"], "ctors": [], "bus": True}}
    regs = frozenset({"UARTDR", "UARTFR", "UARTIBRD", "UARTFBRD", "UARTLCR_H", "UARTCR", "UARTIMSC", "UARTRIS",
                      "UARTDR.DATA"})
    assert M.from_library("RP2040", "UART", "UART", {}, cat, None, regs) == ("UART.PL011", "uart")
    assert M.from_library("RP2040", "UART", "UART", {}, cat, None, regs - {"UARTFR"}) == (None, None)


def test_placeholder_xs_in_a_device_name_spell_no_vendor():
    """CH32V00xxx's xxx is a placeholder; read as letters it shared a run with XMC4XXX and MSP430F2XXX and took
    their UART and watchdog. Catches: a WCH USART modelled as an Infineon XMC UART."""
    cat = {"UART.XMC4XXX_UART": {"outputs": ["IRQ"], "ctors": [], "bus": True}}
    assert M.from_library("CH32V00xxx", "USART", "USART", {"USART": {"UART": 1}}, cat, None,
                          frozenset({"STATR", "DATAR"}))[0] is None


def test_prune_dangling_trims_a_list_of_blocks_to_those_declared():
    """An AFIO block lists seven GPIO ports; a chip with five keeps those five, and a list naming none of the
    declared blocks goes. Catches: 'No variable from reference gpioPortF' failing the whole GD32VF103 file."""
    text = ("gpioPortA: GPIOPort.P @ sysbus 0x1000\n\ngpioPortB: GPIOPort.P @ sysbus 0x2000\n\n"
            "afio: GPIOPort.AFIO @ sysbus 0x3000\n    gpioPorts: [gpioPortA, gpioPortB, gpioPortF]\n\n"
            "odd: Misc.O @ sysbus 0x4000\n    ports: [gpioPortX]\n    size: 0x400\n")
    out, notes = M.prune_dangling(text)
    assert "gpioPorts: [gpioPortA, gpioPortB]" in out and "ports:" not in out and "size: 0x400" in out, out
    assert any("gpioPortF" in n for n in notes) and any("gpioPortX" in n for n in notes), notes


def test_learn_marks_the_blocks_another_block_wires_into(work):
    """A shipped file that wires a GPIO port into exti marks the exti example as one that takes wires; a block
    nothing wires into is not marked. generate() then gives no wire to a class whose examples never take one
    (STM32WBA_EXTI is no GPIO receiver: Renode crashes casting it). Catches: stm32l552 failing to load once its
    EXTI matched the WBA's."""
    if True:
        d = Path(work)
        repl = d / "c.repl"
        repl.write_text("gpioPortA: GPIOPort.STM32_GPIOPort @ sysbus 0x48000000\n    [0-15] -> exti@[0-15]\n\n"
                        "exti: IRQControllers.STM32F4_EXTI @ sysbus 0x40010400\n\n"
                        "timer2: Timers.STM32_Timer @ sysbus 0x40000000\n", encoding="utf-8")
        svd = d / "c.svd"
        svd.write_text(C.svd_text("C", [
            {"name": "GPIOA", "base": 0x48000000, "regs": [C.reg("MODER", 0)], "group": "GPIO"},
            {"name": "EXTI", "base": 0x40010400, "regs": [C.reg("IMR", 0)], "group": "EXTI"},
            {"name": "TIM2", "base": 0x40000000, "regs": [C.reg("CR1", 0)], "group": "TIM"}]), encoding="utf-8")
        known = {k["renode_name"]: k for k in M.learn([(repl, svd)])}
    assert known["exti"]["receives"] and not known["timer2"]["receives"] and not known["gpioPortA"]["receives"]


def test_riscv_memory_is_whole_pages_and_the_rounding_is_noted():
    """Renode's RISC-V cores map memory in 4 KB pages: CH32V003's 2 KB SRAM is placed as 4 KB, with a note; a
    Cortex-M chip's memory keeps its size. Catches: 'memory size 0x800 must be aligned to guest page size'."""
    mem = [{"name": "flash", "base": "0x0", "size": "0x4000"}, {"name": "sram", "base": "0x20000000", "size": "0x800"}]
    text, notes = N.memory_text(mem, N.RISCV_PAGE)
    assert "    size: 0x1000" in text and "    size: 0x4000" in text and notes == ["sram: 0x800 rounded up to 0x1000 (whole 0x1000 pages)"]
    text, notes = N.memory_text(mem)
    assert "    size: 0x800" in text and notes == []


def test_a_crash_while_wiring_blames_the_block_of_the_class_or_the_reference():
    """Renode can fail with no file line: a class it cannot cast (blame that class's block) or a variable that
    does not exist (blame the block naming it); a line number still wins. Catches: STM32C011 reported as not
    running at all instead of loading without one EXTI."""
    text = ("exti: IRQControllers.STM32WBA_EXTI @ sysbus 0x40021800\n\n"
            "afio: GPIOPort.STM32F1AFIO @ sysbus 0x40010000\n    gpioPorts: [gpioPortA, gpioPortF]\n")
    cast = "[ERROR] Unable to cast object of type 'Antmicro.Renode.Peripherals.IRQControllers.STM32WBA_EXTI' to type 'X'"
    assert N.culprit(text, cast) == "exti"
    assert N.culprit(text, "[ERROR] No variable from reference '[ReferenceValue: gpioPortF]'.") == "afio"
    assert N.culprit(text, "Error E38\nAt /x/c.repl:3:5") == "afio"
    assert N.culprit(text, "something else") is None


MANUAL = """\
Table 7. Peripheral register boundary addresses
          0x4001 3800 - 0x4001 3BFF   1 KB        USART1               Section 26.8.15 on page 828
          0x4001 2C00 - 0x4001 2FFF   1 KB        TIM1                 Section 17.4.29 on page 442
          0x4001 3400 - 0x4001 37FF   1 KB        Reserved                          -
              0x5000 0000-0x5000 03FF         1Kbytes                 GPIOA
              0x4001 4400-0x4001 404C                                 TIM16
17.4.1           TIM1 control register 1 (TIM1_CR1) . . . . . . . . . 407
17.4.1           TIM1 control register 1 (TIM1_CR1)
                 Address offset: 0x00
                Bits 9:8 CKD[1:0]: Clock division
                 Bit 7 ARPE: Auto-reload preload enable
          Bits 15:12 Reserved, must be kept at reset value.
                   Bit 0 CEN: Counter enable
17.4.11         TIM1 capture/compare enable register
                 (TIM1_CCER)
                 Address offset: 0x20
                   Bit 0 CC1E: Capture/Compare 1 output enable
26.8.1  USART control register 1 (USART_CR1)
                 Address offset: 0x00
                   Bit 0 UE: USART enable
9.4.1. GPIO port mode register (GPIOx_MODER) (x = A, B, F)
Address offset: 0x00
     31:0          MODEy[1:0]           RW                          00: Input mode
20.1.1 TIM16 control register 1 (TIMx_CR1)
Address offset: 0x00
      0             CEN                  RW                0        Counter enable
"""


def test_svd_from_a_reference_manual_reads_the_address_table_headings_and_both_field_layouts(work):
    """The address table gives each block's base (a typo'd end address, 0x4001 4400-0x4001 404C, still makes a
    1 KB block; Reserved rows are no blocks); registers go to a block by the register-map section the table
    names (TIM1 -> 17.4), else by name (USART_CR1 -> USART1, GPIOx_MODER -> GPIOA, TIMx_CR1 -> TIM16); a
    heading whose name wrapped onto the next line is joined; ST's prose fields and the table fields both read,
    MODEy[1:0] over 32 bits is MODE0..MODE15; a table-of-contents line is no heading. Catches: TIM1_CCER's
    fields read into the register before it, GPIO MODER as one 32-bit field."""
    svd, stats = D.build(MANUAL, "DEMO", "CM0PLUS", absent=["TIM3"])
    (Path(work) / "m.svd").write_text(svd, encoding="utf-8")
    S = M.read_svd(Path(work) / "m.svd")
    p = S["peripherals"]
    assert set(p) == {"USART1", "TIM1", "GPIOA", "TIM16"}, set(p)
    assert p["TIM1"]["base"] == 0x40012C00 and p["TIM16"]["base"] == 0x40014400 and p["TIM16"]["size"] == 0x400
    assert {"CR#.CKD", "CR#.ARPE", "CR#.CEN", "CCER.CC#E"} <= p["TIM1"]["regs"], sorted(p["TIM1"]["regs"])
    assert "CR#.CC#E" not in p["TIM1"]["regs"]
    assert "CR#.UE" in p["USART1"]["regs"] and "CR#.CEN" in p["TIM16"]["regs"]
    modes = {r for r in p["GPIOA"]["regs"] if r.startswith("MODER.")}
    assert modes == {"MODER.MODE#"} and (0, 30, 2) in p["GPIOA"]["shape"] and len(p["GPIOA"]["shape"]) == 16
    assert stats["registers"] == 5 and "<cpu>" in svd and "CM0PLUS" in svd



def test_what_a_loading_model_cannot_do_is_in_its_notes(tmp_path):
    """An I2C of the register layout with TIMINGR (every STM32 since the F0: RM0091 26.7) on Renode's F1 class, SysTick without a clock and timers at a
    borrowed one. Catches: STM32U575's model, whose I2C answers nothing, coming out with a verdict LOADS and no word of it; the F1's own I2C, or the
    right class, called wrong."""
    import evaluate  # noqa: F401 - it puts a cache before read_svd: a file written again must still be read again

    def svd(*regs):
        f = tmp_path / "chip.svd"
        one = "".join(f"<register><name>{r}</name><addressOffset>{4 * i:#x}</addressOffset></register>" for i, r in enumerate(regs))
        f.write_text(f"<device><name>X</name><peripherals><peripheral><name>I2C1</name><baseAddress>0x40005400</baseAddress><registers>{one}</registers>"
                     "</peripheral></peripherals></device>", encoding="utf-8")
        return M.read_svd(f)
    text = ("// systickFrequency not set (no manual): SysTick timing is wrong\nnvic: IRQControllers.NVIC @ sysbus 0xE000E000\n\n{}: {} @ sysbus <0x40005400, +0x400>\n"
            "    -> nvic@23\n\ntimer2: Timers.STM32_Timer @ sysbus <0x40000000, +0x400>\n    frequency: 10000000\n")
    old, new = "I2C.STM32F1_I2C", "I2C.STM32F7_I2C"
    for cls, regs, wrong in ((old, ("I2C_CR1", "I2C_TIMINGR"), True), (old, ("CR1", "TIMINGR"), True), (old, ("CR1", "CCR", "TRISE"), False), (new, ("CR1", "TIMINGR"), False)):
        notes = N.not_modelled(text.format("i2c1", cls), svd(*regs))
        assert any(n.startswith("i2c1: not modelled") for n in notes) is wrong, (cls, regs, notes)
        assert any("systickFrequency not set" in n for n in notes) and any(n.startswith("timer2") and "10 MHz" in n for n in notes), notes


def test_a_missing_input_names_its_source(tmp_path):
    """Catches: a traceback for a file that isn't there, or one told without where to get it."""
    here = tmp_path / "there.svd"
    here.write_text("x", encoding="utf-8")
    assert N.missing_inputs([here]) is None
    said = N.missing_inputs([here, N.local_path("dl\\svd\\NOT_THERE.svd"), N.local_path("dl/cmsis-svd-data/data/STMicro/A.svd"), N.local_path("dl/cmsis-svd-stm32/b.svd")])
    assert said.startswith("3 input") and all(w in said for w in ("dl/svd/NOT_THERE.svd: the line of urls.txt", "cmsis-svd/cmsis-svd-data", "modm-io/cmsis-svd-stm32")), said
