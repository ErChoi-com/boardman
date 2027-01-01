"""run_firmware says so when the firmware and the board's chip don't belong together.

Firmware for an STM32F072 on an STM32F407 board ran with errors: [], and so did a write to an address
where nothing exists: Renode only warns, and its warnings were turned off. Turning them all into
errors would be no fix, as good firmware causes many (registers Renode's chip files name but don't model).

The firmware here is a few hand-made instructions, so only Renode is needed, no compiler.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import firmware as F
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project
from quality import properties as P

F411, F072 = ("MCU_ST_STM32F4:STM32F411CEUx", "STM32F411CEUx"), ("MCU_ST_STM32F0:STM32F072CBTx", "STM32F072CBTx")


def _sch(work, chip):
    sch = create_project(str(work / chip[1]), "b")["schematic"]
    SC.add_symbol(sch, chip[0], 101.6, 101.6, ref="U1", value=chip[1])
    return sch


def _elf(work, address):
    """An ELF for any Cortex-M: write 1 to address, read address + 4, then loop. Renode finds the vector
    table by the first section, so the section headers and an (empty) symbol table are needed."""
    code = struct.pack("<6HI", 0x4802, 0x2101, 0x6001, 0x6841, 0xE7FE, 0xBF00, address)
    image = struct.pack("<2I", 0x20001000, 0x08000041).ljust(0x40, b"\0") + code
    names = b"\0.text\0.symtab\0.strtab\0"
    at = 84 + len(image)                                            # file: header, segment, image, names, symbols, sections
    head = b"\x7fELF\x01\x01\x01".ljust(16, b"\0") + struct.pack(
        "<2H5I6H", 2, 40, 1, 0x08000041, 52, at + len(names) + 16, 0x05000000, 52, 32, 1, 40, 4, 3)
    load = struct.pack("<8I", 1, 84, 0x08000000, 0x08000000, len(image), len(image), 5, 4)
    sections = [(0,) * 10, (1, 1, 6, 0x08000000, 84, len(image), 0, 0, 4, 0),
                (7, 2, 0, 0, at + len(names), 16, 3, 1, 4, 16), (15, 3, 0, 0, at, len(names), 0, 0, 1, 0)]
    f = work / f"fw_{address:08x}.elf"
    f.write_bytes(head + load + image + names + bytes(16) + b"".join(struct.pack("<10I", *x) for x in sections))
    return str(f)


def _pins(work, mcu):
    f = work / "pins.json"
    f.write_text(json.dumps({"mcu": mcu, "pins": {"PA5": {"function": "GPIO_Output"}}}), encoding="utf-8")
    return str(f)


def test_an_access_to_nowhere_is_an_error(work):
    """0x50070000 (reserved on every F4) and 0x48000400 (port B on an F0, nothing on an F4).
    Catches: Renode's warning not asked for, or not read."""
    sch = _sch(work, F411)
    for address in (0x50070000, 0x48000400):
        out = F.run_firmware(sch, _elf(work, address), seconds=0.01)
        assert len(out["errors"]) == 1, out
        e = out["errors"][0]
        assert e.startswith(f"read and write at 0x{address:08X} to 0x{address + 4:08X}, first from code at 0x80000"), e
        assert "the STM32F411CEUx has nothing there" in e, e
        assert not [x for x in out["not_modelled"] if "0x" in x], out["not_modelled"]


def test_real_addresses_are_no_error(work):
    """RAM, a modelled register, and the F0's flash interface, which Renode names but doesn't model.
    Catches: every Renode warning turned into an error."""
    for chip, address in ((F411, 0x20000100), (F411, 0x40020014), (F072, 0x40022000)):
        out = F.run_firmware(_sch(work / f"{address:x}", chip), _elf(work, address), seconds=0.01)
        assert out["errors"] == [] and out["ran_seconds"] >= 0.01, (hex(address), out)
        if address == 0x40022000:       # the warning was there to be told apart
            log = (work / f"{address:x}" / chip[1] / "renode" / "renode.log").read_text(encoding="utf-8", errors="replace")
            assert "(tag: 'FLASH_INTERFACE')" in log and "non existing peripheral at 0x40022000" in log, log[-2000:]


def test_a_real_register_renode_leaves_out_is_not_an_error(work):
    """CCM RAM and the core's cycle counter: good firmware uses both. They are named under
    not_modelled. Catches: 'firmware for another chip' said of them, or nothing said at all."""
    for address in (0x10000000, 0xE0001000):
        out = F.run_firmware(_sch(work / f"{address:x}", F411), _elf(work, address), seconds=0.01)
        said = [x for x in out["not_modelled"] if f"0x{address:08X}" in x]
        assert out["errors"] == [] and len(said) == 1 and "Renode has nothing there" in said[0], out


# registers the reference manuals give, some of them in no SVD file; and addresses no chip of the family has
REAL = {
    "STM32F407VGT6": (0x40013800, 0x40012000, 0x40040000, 0x50060800, 0x10000000, 0x40024000, 0x1FFF7A10, 0xA0000000, 0x60000000),
    "STM32F412CGUx": (0x40013400, 0x40007400, 0xE0001000, 0xE0000000, 0xE0040000), "STM32F103C8T6": (0x40005C00, 0x40006000, 0x40022000, 0x1FFFF7E8, 0x42420060),
    "STM32F072CBTx": (0x40006C00, 0x40006000, 0x40007400, 0x1FFFF7AC, 0x1FFFF800, 0x48000000), "STM32F746VGTx": (0x1FF0F420, 0xA0001000, 0x40015800, 0x100, 0x00200000),
    "STM32H753ZITx": (0x58000400, 0x52005000, 0x58004800, 0x1FF1E800, 0x38800000, 0x52009000, 0x40040000, 0x40080000,
                      0x10000000), "STM32L072CBTx": (0x08080000, 0x1FF80050, 0x40005C00, 0x40025000),
    "nRF52840-QIAA": (0x10000060, 0x1000120C, 0x5002A000, 0x40000EE4, 0xF0000FE0, 0x4006EC00, 0x4006ED14, 0x12000000), "stm32f411ce": (0x40013800,)}
NOWHERE = {
    "STM32F407VGT6": (0x48000400, 0x50070000, 0x58024400, 0x00200000, 0xF0000000), "STM32F072CBTx": (0x40023C00, 0x50000000, 0x60000000),
    "STM32F103C8T6": (0x48000400, 0x40023800), "STM32F746VGTx": (0x48000000, 0x58024400), "STM32H753ZITx": (0x48000400, 0x40023800),
    "STM32L072CBTx": (0x40023800, 0x48000400), "nRF52840-QIAA": (0x40080000, 0x48000400)}


def test_each_family_knows_its_own_addresses():
    for part, addresses in REAL.items():
        assert [hex(a) for a in addresses if not F._is_real(a, part)] == [], part
    for part, addresses in NOWHERE.items():
        assert [hex(a) for a in addresses if F._is_real(a, part)] == [], part


def test_a_family_without_an_address_table_says_not_checked(work):
    """And every family Renode runs has a table. Catches: a CPU file added without one, and its accesses passing as fine."""
    names = ("STM32F030C8", "STM32F042C6", "STM32F072CB", "STM32F103C8", "STM32F407VG", "STM32F412CG", "STM32F429VI",
             "STM32F746VG", "STM32F777VI", "STM32H753VI", "STM32L072CB", "nRF52840", "nRF52833", "nRF54L15")
    assert {F.renode_cpu(n) for n in names} == {cpu for _, cpu in F.RENODE_CPUS}
    assert [n for n in names if F._is_real(0xF1000000, n) is not False] == []
    log = work / "renode.log"
    log.write_text("1 [WARNING] sysbus: [cpu: 0x80] ReadByte from non existing peripheral at 0xF1000000.", encoding="utf-8")
    errors, notes = F._nothing_there(log, "STM32U575ZI")
    assert errors == [] and len(notes) == 1 and "not checked" in notes[0] and "STM32U575ZI" in notes[0], notes


def test_what_renode_only_names_is_told_once_each(work):
    """Renode 1.17.1's three ways to say that there is nothing (the forms are from its own logs), mixed: each named peripheral
    once, with its registers and never as an error. Catches: a form not read (F405 firmware that waits for the ADC for ever came
    back with nothing said), a peripheral lost among another's accesses, one line per register."""
    named = {"ADC1": 0x40012000, "DAC": 0x40007400, "SDIO": 0x40012C00, "TSC": 0x40024000, "SPI1_/_I2S1": 0x40013000}
    svd = ("ReadDoubleWord from an unimplemented register {n}:{r} ({a}), returning a value from SVD: 0x0",
           "WriteDoubleWord of value 0x3 to an unimplemented register {n}:{r} ({a}) generated from SVD")
    tag = ("(tag: '{n}') ReadDoubleWord from non existing peripheral at {a}.", "(tag: '{n}') WriteDoubleWord to non existing peripheral at {a}, value 0x1.")

    def gen(rng):
        kind = {n: rng.choice((svd, tag)) for n in named}
        return kind, [(rng.choice(sorted(named)), rng.randrange(2), rng.randrange(8)) for _ in range(rng.randrange(1, 40))], rng.random() < 0.5

    def told(case):
        kind, said, nowhere = case
        lines = [kind[n][w].format(n=n, r=f"R{r}", a=f"0x{named[n] + 4 * r:X}") for n, w, r in said]
        if nowhere:
            lines.insert(len(lines) // 2, "ReadDoubleWord from non existing peripheral at 0x50070000.")
        log = work / "renode.log"
        log.write_text("\n".join(f"12:00:00.0000 [WARNING] sysbus: [cpu: 0x80000DC] {x}" for x in lines), encoding="utf-8")
        return F._nothing_there(log, "STM32F407VG")

    def holds(case, out):
        kind, said, nowhere = case
        errors, unmodelled = out
        assert len(errors) == nowhere and all("0x50070000" in e for e in errors), errors
        assert [u.split(":")[0].replace(" ", "_") for u in unmodelled] == list(dict.fromkeys(n for n, _, _ in said)), unmodelled
        for n, _, r in said:
            line = next(u for u in unmodelled if u.startswith(n.replace("_", " ")))
            assert f"R{r}" in line if kind[n] is svd else "0x" in line, (n, r, line)
    P.postcondition(told, gen, holds, seeds=range(60))


def test_a_missing_peripheral_is_told_on_each_family(work):
    """An access to a peripheral that Renode lacks, on six chips whose files say so in different ways. The addresses are the
    reference manuals' (memory map). Catches: `not_modelled` silent, as it was on F1, F4 and F7, or the family's own peripheral called an error."""
    for lib, value, address, name in (("STM32F4:STM32F411CEUx", "STM32F411CEUx", 0x40012000, "ADC1"), ("STM32F1:STM32F103C8Tx", "STM32F103C8T6", 0x40012400, "ADC1"),
                                      ("STM32F7:STM32F746VGTx", "STM32F746VGT6", 0x40007400, "DAC"), ("STM32F0:STM32F072CBTx", "STM32F072CBT6", 0x40007400, "DAC"),
                                      ("STM32H7:STM32H753VITx", "STM32H753VIT6", 0x40007400, "DAC1"), ("STM32L0:STM32L072CBTx", "STM32L072CBT6", 0x40007400, "DAC")):
        out = F.run_firmware(_sch(work, (f"MCU_ST_{lib}", value)), _elf(work, address), seconds=0.01)
        # by its name, or by its address where the chip's file has none, or where Renode couldn't fetch the SVD file that has it
        assert out["errors"] == [] and [x for x in out["not_modelled"] if x.startswith(f"{name}:") or f"0x{address:08X}" in x], (value, out["not_modelled"])


def test_only_another_chip_line_is_refused(work):
    """Names as CubeMX, CMSIS, KiCad and the shops write them. Catches: a range symbol or an order code taken for
    another chip, a text that names no chip refused, and another line let through."""
    class Board:
        mcu = "U1"
    said = {}

    def refused(named, *parts):
        Board.part_names = list(parts)
        try:
            said[named] = F._refuse_other_chip(Board, _pins(work, named))
        except ValueError as e:
            assert named in str(e) and parts[0] in str(e), e
            return True
        return False
    f407, f072 = ("STM32F407VGT6", "STM32F407VGTx"), ("STM32F072C_8-B_Tx", "STM32F072C_8-B_Tx")
    for named in ("STM32F407VETx", "STM32F407V(E-G)Tx", "STM32F407xx", "stm32f407vg", "STM32F407VGT6TR", "STM32F4", "STM32F4xx",
                  "STM32F40x", "STM32", "S", "MCU", "F407", "cortexm4", "genericSTM32F407VGT6", "STM32F4DISCOVERY", "STM32F405/407",
                  "STM8S003", "PIC18F4550"):
        assert not refused(named, *f407), named
    for named in ("S", "MCU", "cortexm4", "STM32F405/407", "STM8S003", "PIC18F4550"):     # let through, and said so
        assert len(said[named]) == 1 and "not compared" in said[named][0] and named in said[named][0], said[named]
    assert said["STM32F4DISCOVERY"] == said["STM32F407xx"] == []
    for named in ("STM32F072C8Tx", "STM32F072CBT6", "STM32F072C(8-B)Tx"):
        assert not refused(named, *f072), named
    assert not refused("nRF52840_xxAA", "nRF52840-QIAA", "nRF52840") and not refused("STM32F072CBTx", "MCU", "STM32F072C8Tx")
    assert not refused("STM32G0B1CBT6", "STM32G0B1C_B-C-E_Tx")
    m328, t85 = ("ATmega328P-AU", "ATmega328P-A"), ("ATtiny85-20PU", "ATtiny85-20P")
    for named, parts in (("ATmega328 16MHz", m328), ("ATtiny85 8MHz", t85), ("STM32F4 168MHz", f407), ("STM32F4 1MB", f407), ("STM32 F407", f407)):
        assert not refused(named, *parts) and said[named] == [], (named, said[named])
    assert not refused("ATmega328P", "ATmega328PB-AU", "ATmega328PB-A") and "usually runs" in said["ATmega328P"][0]
    for named, parts in (("ATmega328P", m328), ("atmega328", m328), ("m328p", m328), ("t85", t85), ("ATtiny25/45/85", t85)):
        assert not refused(named, *parts), named
    for named, parts in (("ATmega32", m328), ("ATmega32A", m328), ("ATmega32U4", m328), ("ATmega 32U4", m328), ("ATmega328PB", m328), ("ATtiny8", t85), ("m2560", m328)):
        assert refused(named, *parts), named
    assert refused("ATmega32", "ATmega32U4-AU", "ATmega32U4-A")
    for named, parts in (("STM32F072C8T6", f407), ("STM32F405RGT6", f407), ("STM32F411CEU6", f407), ("STM32F407VGT6", f072),
                         ("nRF52832", ("nRF52840", "nRF52840")), ("nRF5340", ("nRF52840", "nRF52840")), ("RP2040", f407), ("ATtiny85", ("ATmega328P-AU", "ATmega328P-A"))):
        assert refused(named, *parts), named


def test_firmware_for_another_chip_is_not_run(work, monkeypatch):
    """The pin file names an F072, the board has an F411: refused before Renode starts, naming both.
    CubeMX's 'x' and a name with no package code still mean the same chip."""
    def started():
        raise RuntimeError("Renode was started")
    monkeypatch.setattr(F, "renode_exe", started)
    sch, elf = _sch(work, F411), _elf(work, 0x20000100)
    for mcu, refused in (("STM32F072C8Tx", True), ("STM32F401CEUx", True), ("STM32F411CEUx", False),
                         ("STM32F411CEU6", False), ("STM32F411", False)):
        try:
            F.run_firmware(sch, elf, firmware=_pins(work, mcu), seconds=0.01)
        except ValueError as e:
            assert refused and mcu in str(e) and "STM32F411CEUx" in str(e), (mcu, e)
        except RuntimeError as e:
            assert not refused and "Renode was started" in str(e), (mcu, e)
        else:
            raise AssertionError(mcu)


def test_firmware_for_another_chip_is_not_run_on_an_avr_board(work):
    """Catches: the check left to Renode's branch, so the AVR simulator takes the file first."""
    avr = ("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-A")
    try:
        F.run_firmware(_sch(work, avr), _elf(work, 0x20000100), firmware=_pins(work, "ATmega32U4"), seconds=0.01)
    except ValueError as e:
        assert "ATmega32U4" in str(e) and "ATmega328P-A" in str(e) and "not run" in str(e), e
    else:
        raise AssertionError("ran")


def test_the_chip_is_known_by_its_symbol_when_the_value_does_not_say(work):
    """Catches: the Value alone deciding which addresses are real, so that with 'MCU' nothing is ever an error."""
    out = F.run_firmware(_sch(work, (F411[0], "MCU")), _elf(work, 0x50070000), seconds=0.01)
    assert len(out["errors"]) == 1 and "0x50070000" in out["errors"][0], out


def test_accesses_are_grouped_and_known_gaps_are_not_errors(work):
    """A polling loop is one line; a real block Renode leaves out is no error, and is told, by its name where Renode has one."""
    w = "12:00:00.0000 [WARNING] sysbus: [cpu: 0x80000DC] {} non existing peripheral at {}"
    log = work / "renode.log"
    log.write_text("\n".join([w.format("ReadDoubleWord from", "0x40023C1C.")] * 500 + [
        w.format("WriteByte to", "0x40023C28, value 0x20."),
        w.format("ReadDoubleWord from", "0x5C001000."), w.format("ReadDoubleWord from", "0xE0042004."),
        "12:00:00.0000 [WARNING] sysbus: [cpu: 0x80000DC] (tag: 'CRS') ReadDoubleWord from non existing peripheral at 0x40006C00.",
        "12:00:00.0000 [WARNING] sysbus: ReadDoubleWord from non existing peripheral at 0x48000400.",
        w.format("ReadDoubleWord from", "0x1FF1E800.")]), encoding="utf-8")
    errors, unmodelled = F._nothing_there(log, "STM32H753ZI")
    assert [e.split(":")[0] for e in errors] == ["read and write at 0x40023C1C to 0x40023C28, first from code at 0x80000DC",
                                                 "read at 0x48000400"], errors
    assert [e.split(",")[0] for e in unmodelled] == ["CRS: Renode has no model of it; read at 0x40006C00", "read at 0x1FF1E800"], unmodelled
    log.write_text("\n".join(w.format("ReadByte from", f"0x{0xF1000000 + 0x400 * i:08X}.") for i in range(50)), encoding="utf-8")
    errors, unmodelled = F._nothing_there(log, "STM32F407")
    assert unmodelled == []
    assert len(errors) == F.MAX_ERRORS + 1 and errors[-1].startswith("and 30 more"), errors[-2:]


def test_a_program_for_a_sister_chip_is_told(work):
    """By the start-up file that its debug information names, and by a stack above the RAM (128 KB on an F411: DS10314). Catches: an F405's program
    run on an F411 without a word; one built for the board's own chip, in another flash size, called foreign."""
    for i, (named, stack, said) in enumerate((("startup_stm32f405xx.s", 0x20001000, "compiled for an STM32F405"), ("startup_stm32f411xe.s", 0x20001000, None),
                               ("stm32f4xx.h", 0x20020000, None), ("", 0x20030000, "up to 0x20020000"), ("Inc/stm32f429xx.h", 0x20001000, "STM32F429"))):
        elf = Path(_elf(work, 0x20000100))
        elf.write_bytes(elf.read_bytes().replace(struct.pack("<I", 0x20001000), struct.pack("<I", stack), 1) + b"\0" + named.encode() + b"\0")
        out = F.run_firmware(_sch(work / f"b{i}", F411), str(elf), seconds=0.01)
        assert [said in e for e in out["errors"]] == ([True] if said else []), (named, out["errors"])
