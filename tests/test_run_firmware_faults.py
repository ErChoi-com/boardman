"""run_firmware says so when the firmware and the board's chip don't belong together.

Firmware for an STM32F072 on an STM32F407 board ran with errors: [], and so did a write to an address
where nothing exists: Renode only warns, and its warnings were turned off. Turning them all into
errors would be no fix, as good firmware causes many (registers Renode's chip files name but don't model).

The firmware here is a few hand-made instructions, so only Renode is needed, no compiler.
"""
from __future__ import annotations

import json
import struct

import kicad_mcp  # noqa: F401
from kicad_mcp import firmware as F
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project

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
    """0x50060000 (reserved on an F411) and 0x48000400 (port B on an F0, nothing on an F4).
    Catches: Renode's warning not asked for, or not read."""
    sch = _sch(work, F411)
    for address in (0x50060000, 0x48000400):
        out = F.run_firmware(sch, _elf(work, address), seconds=0.01)
        assert len(out["errors"]) == 1, out
        e = out["errors"][0]
        assert e.startswith(f"read and write at 0x{address:08X} to 0x{address + 4:08X}, first from code at 0x80000"), e
        assert "STM32F411CEUx has nothing there" in e, e


def test_real_addresses_are_no_error(work):
    """RAM, a modelled register, and the F0's flash interface, which Renode names but doesn't model.
    Catches: every Renode warning turned into an error."""
    for chip, address in ((F411, 0x20000100), (F411, 0x40020014), (F072, 0x40022000)):
        out = F.run_firmware(_sch(work / f"{address:x}", chip), _elf(work, address), seconds=0.01)
        assert out["errors"] == [] and out["ran_seconds"] >= 0.01, (hex(address), out)
        if address == 0x40022000:       # the warning was there to be told apart
            log = (work / f"{address:x}" / chip[1] / "renode" / "renode.log").read_text(encoding="utf-8", errors="replace")
            assert "(tag: 'FLASH_INTERFACE')" in log and "non existing peripheral at 0x40022000" in log, log[-2000:]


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


def test_accesses_are_grouped_and_known_gaps_are_not_errors(work):
    """A polling loop is one line; a real block Renode leaves out without a tag is no error."""
    w = "12:00:00.0000 [WARNING] sysbus: [cpu: 0x80000DC] {} non existing peripheral at {}"
    log = work / "renode.log"
    log.write_text("\n".join([w.format("ReadDoubleWord from", "0x4001381C.")] * 500 + [
        w.format("WriteByte to", "0x40013828, value 0x20."),
        w.format("ReadDoubleWord from", "0x5C001000."),
        "12:00:00.0000 [WARNING] sysbus: [cpu: 0x80000DC] (tag: 'CRS') ReadDoubleWord from non existing peripheral at 0x40006C00.",
        "12:00:00.0000 [WARNING] sysbus: ReadDoubleWord from non existing peripheral at 0x70000000."]), encoding="utf-8")
    errors = F._nothing_there(log, "stm32h753", "STM32H753ZI")
    assert [e.split(":")[0] for e in errors] == ["read and write at 0x4001381C to 0x40013828, first from code at 0x80000DC",
                                                 "read at 0x70000000"], errors
    assert len(F._nothing_there(log, "stm32f4", "STM32F407")) == 3       # the exception is that chip's alone
    log.write_text("\n".join(w.format("ReadByte from", f"0x{0x60000000 + 0x400 * i:08X}.") for i in range(50)), encoding="utf-8")
    errors = F._nothing_there(log, "stm32f4", "STM32F407")
    assert len(errors) == F.MAX_ERRORS + 1 and errors[-1].startswith("and 30 more"), errors[-2:]
