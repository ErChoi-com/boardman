"""run_firmware on an STM32F4: raw bytes typed into a UART, a fault said by its cause, and a flash chip's select called S#.

Why: a flight controller's firmware used the floating point unit before turning it on and died before its first line of
output, and the run came back with no error at all. A receiver's frames are binary, and only text could be sent. A
Micron flash (its chip select is S#) was left out of the simulation as wired to nothing.
"""
from __future__ import annotations

import shutil
import subprocess

import pytest

from kicad_mcp.sim import firmware as F
from kicad_mcp.sim.cortex_fault import fault
from kicad_mcp.design.netlist_design import design_from_netlist

NET = """U1 MCU_ST_STM32F4:STM32F405RGTx STM32F405RGT6
U2 Memory_Flash:MT25QUxxxxxx1xW7 MT25QL128ABA1EW7-0SIT Package_SON:WSON-8-1EP_8x6mm_P1.27mm_EP3.4x4.3mm Size=128Mbit
U3 Interface_CAN_LIN:TCAN332G TCAN332G Package_TO_SOT_SMD:SOT-23-8
J1 Connector_Generic:Conn_01x05 X Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical
+3V3: U1.VDD U1.VDDA U1.VBAT U2.VCC U2.3 U2.7 U3.VCC
GND: U1.VSS U1.VSSA U2.VSS U2.PAD U3.GND J1.1
FCS: U1.PA15 U2.1
FCK: U1.PB3 U2.6
FSO: U1.PB4 U2.2
FSI: U1.PB5 U2.5
CTX: U1.PB9 U3.TXD
CRX: U1.PB8 U3.RXD
CH: U3.CANH J1.2
CL: U3.CANL J1.3
RX: U1.PA10 J1.4
VC: U1.VCAP_1 U1.VCAP_2 J1.5
NC: U1.*
"""
C = """#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
extern uint32_t _estack;
static void hex(uint32_t v) { for (int k = 4; k >= 0; k -= 4) R(0x40011004) = "0123456789ABCDEF"[v >> k & 15]; }
static uint32_t spi(uint32_t b) { R(0x40003C0C) = b; while (!(R(0x40003C08) & 1)) { } return R(0x40003C0C); }
void Reset_Handler(void)
{
    if (R(0x20000000 + 0x1000) == 1) __asm__("vmov s0, r0");
    R(0x40023830) |= 3; R(0x40023844) |= 1 << 4; R(0x40023840) |= 1 << 15;
    R(0x40020018) = 1u << 15; R(0x40020000) = (R(0x40020000) & ~(3u << 30 | 3u << 20)) | 1u << 30 | 2u << 20; R(0x40020024) |= 7 << 8;
    R(0x40020400) = (R(0x40020400) & ~(63u << 6)) | 42u << 6; R(0x40020420) |= 6u << 12 | 6u << 16 | 6u << 20;
    R(0x40003C00) = 0x347; R(0x40011008) = 139; R(0x4001100C) = 1 << 13 | 1 << 3 | 1 << 2;
    R(0x40020018) = 1u << 31; spi(0x9F);
    for (int k = 0; k < 3; k++) hex(spi(0));
    R(0x40020018) = 1u << 15;
    for (;;) if (R(0x40011000) & 1 << 5) hex(R(0x40011004));
}
__attribute__((section(".isr_vector"), used)) const void *vectors[16] = {&_estack, Reset_Handler, [2 ... 6] = 0};
"""
LD = """MEMORY { FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 64K RAM (rwx) : ORIGIN = 0x20000000, LENGTH = 16K }
_estack = 0x20004000; SECTIONS { .text : { KEEP(*(.isr_vector)) *(.text*) *(.rodata*) } > FLASH }
"""


def _built(work, text=C):
    gcc = shutil.which("arm-none-eabi-gcc")
    assert gcc, "arm-none-eabi-gcc is needed to build the test firmware"
    (work / "fw.c").write_text(text, encoding="utf-8")
    (work / "fw.ld").write_text(LD, encoding="utf-8")
    subprocess.run([gcc, "-mcpu=cortex-m4", "-mthumb", "-mfpu=fpv4-sp-d16", "-mfloat-abi=hard", "-Os", "-ffreestanding", "-nostdlib", "-T",
                    str(work / "fw.ld"), str(work / "fw.c"), "-o", str(work / "fw.elf")], check=True, capture_output=True)
    return str(work / "fw.elf")


def test_bytes_go_in_the_flash_answers_and_a_fault_is_named(work):
    """The flash's ID is read over SPI3 through its select, four bytes that are no text come back as they were sent, and
    the transceiver on pins that could be I2C too is not reported as a part missing from that bus."""
    sch = design_from_netlist(str(work / "d"), "d", NET, pcb=False)["sch"]
    pins = work / "pins.json"
    pins.write_text('{"mcu": "STM32F405RGT6", "pins": {"PA10": {"function": "USART1_RX"}, "PB3": {"function": "SPI3_SCK"}, '
                    '"PB4": {"function": "SPI3_MISO"}, "PB5": {"function": "SPI3_MOSI"}, "PA15": {"function": "GPIO_Output"}}}', encoding="utf-8")
    run = lambda elf, **kw: F.run_firmware(sch, elf, str(pins), seconds=0.05, out_dir=str(work / "r"), **kw)  # noqa: E731
    out = run(_built(work), inputs=[{"at": 0.02, "uart": "usart1", "hex": "0F A3 00 ff"}])
    assert out["errors"] == [] and out["uart"]["usart1"][-14:] == "20BB180FA300FF", out
    assert not [n for n in out["not_modelled"] if n.startswith("U3")], out["not_modelled"]
    dead = run(_built(work, C.replace("== 1)", "!= 1)")))
    # the fault first, once, by its cause; behind it only what the program had not come to: clocks still off, no baud rate
    assert "FPU instruction while it is off" in dead["errors"][0] and all("the simulator doesn't mind" in e for e in dead["errors"][1:]), dead["errors"]
    for bad in ({"hex": "0G"}, {"hex": ""}, {"text": "a", "hex": "00"}, {"hex": 7}, {}):
        with pytest.raises(ValueError, match="hex"):
            run(str(work / "fw.elf"), inputs=[{"at": 0, "uart": "usart1", **bad}])
    wrong = run(_built(work), inputs=[{"at": 0.01, "part": "U2", "set": {"Nope": 1}}])
    assert any("does not provide a field, method or property Nope" in e for e in wrong["errors"]), wrong["errors"]


def test_a_fault_is_read_from_its_registers():
    assert fault(0, 0, 1, 2) is None
    assert fault(1 << 9 | 1 << 15, 1 << 30, 1, 0x60000000) == {"why": ["bus error on a data access"], "CFSR": "0x00008200", "HFSR": "0x40000000",
                                                               "address": "0x60000000"}
