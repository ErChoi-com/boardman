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
    taken as missing, one pass only (dev left on the dropped spi9), a script edited."""
    text, notes = M.prune_dangling(DANGLING, outside={"nvic"})
    assert text == PRUNED, text
    assert len(notes) == 5, notes
    assert any("spi9" in n and "i2cX" in n for n in notes) and any(n.startswith("dev:") for n in notes), notes
    again, more = M.prune_dangling(text, outside={"nvic"})
    assert again == text and more == [], more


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
