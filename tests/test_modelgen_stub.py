"""A register table written from a datasheet becomes a Renode model whose registers read, write and
clear exactly as the table says, at the place on the bus the table gives.

The generator (kicad_mcp/renode_stub.py, run as modelgen/gen/stub.py) turns each register's
access, or its fields' accesses, into three masks; a wrong mask is a model that silently lets
firmware write a read-only register or never clears a status bit. These tests check the masks,
the table checks that refuse a bad table, the register rows of the generated C# and Python, the
.repl snippet, and the datasheet link, without Renode (modelgen/run/stub/verify.py and
tests/test_firmware.py run the generated models in Renode itself).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STUB_SCRIPT = ROOT / "modelgen" / "gen" / "stub.py"
if str(STUB_SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(STUB_SCRIPT.parent))
import stub  # noqa: E402  (the command-line wrapper; it loads kicad_mcp/renode_stub.py by path)

URL = "https://example.com/parts/demo.pdf"     # a well-formed link; the tests never open it
MMIO_BASE = 0x50000000


def _reg(access, width=8, fields=None):
    r = {"name": "R", "offset": 0, "width_bits": width, "access": access}
    if fields:
        r["fields"] = [{"name": f"F{i}", "lsb": lsb, "width": w, "access": a} for i, (lsb, w, a) in enumerate(fields)]
    return r


def _table(work, name="t", **over):
    """A small I2C table (two registers) with over's keys replaced, written to work/<name>.json."""
    t = {"part": "DEMO7", "bus": "i2c", "i2c_address": "0x4A",
         "registers": [{"name": "VAL", "offset": 0, "width_bits": 16, "reset": "0x1234", "access": "r"},
                       {"name": "CFG", "offset": "0x1", "width_bits": 8, "reset": 5, "access": "rw"}]}
    t.update(over)
    p = work / f"{name}.json"
    p.write_text(json.dumps(t), encoding="utf-8")
    return str(p)


# ---------------------------------------------------------------------------- masks
def test_masks_follow_each_access_type():
    """(read, write, w1c) masks per whole-register access. Catches: a write-only register made
    readable, a w1c register made plainly writable (a write would set bits instead of clearing)."""
    want = {"r": (0xFF, 0, 0), "w": (0, 0xFF, 0), "rw": (0xFF, 0xFF, 0), "w1c": (0xFF, 0, 0xFF)}
    for acc, masks in want.items():
        assert stub.masks(_reg(acc)) == masks, (acc, stub.masks(_reg(acc)))


def test_field_accesses_override_the_register_and_stay_in_width():
    """Fields set the masks bit by bit (rw 3:0, r 7:4, w1c 9:8, w 15:12); bits no field covers read
    as 0 and ignore writes; a field running past the register is cut at its width. Catches: the
    register's own access used when it has fields, a field shifted by the wrong lsb, w1c bits not
    readable, masks wider than the register."""
    r = _reg("rw", 16, [(0, 4, "rw"), (4, 4, "r"), (8, 2, "w1c"), (12, 4, "w")])
    assert stub.masks(r) == (0x03FF, 0xF00F, 0x0300), [hex(m) for m in stub.masks(r)]
    assert stub.masks(_reg("r", 8, [(4, 8, "rw")])) == (0xF0, 0xF0, 0)


# ---------------------------------------------------------------------------- the table checks
def _refused(work, why, **over):
    try:
        stub.load(_table(work, **over))
    except ValueError as e:
        assert why in str(e), (why, str(e))
        return
    raise AssertionError(f"accepted a table with {over}")


def test_bad_tables_are_refused(work):
    """Each mistake is refused with a reason, not turned into a model that answers wrongly.
    Catches: an unknown access read as no access, two registers at one offset (the second
    unreachable; 0x1 and 1 are the same), a 12-bit register on a byte bus, a hook on a register the
    table lacks or of an unknown kind, a datasheet that is not one http(s) URL with a host (it is
    written into a code comment: a newline would end the comment; a falsy non-string such as 0 is
    not "no link"), a register page that is not a page number from 1, straps that are not
    level -> number tables, an I2C address past 7 bits, a file that is not a table at all."""
    regs = lambda extra: [{"name": "VAL", "offset": 0, "width_bits": 8, "access": "r"}] + extra  # noqa: E731
    _refused(work, "bad access", registers=regs([{"name": "X", "offset": 1, "width_bits": 8, "access": "rx"}]))
    _refused(work, "bad access", registers=regs([{"name": "X", "offset": 1, "width_bits": 8, "access": "rw",
                                                  "fields": [{"name": "F", "lsb": 0, "width": 1, "access": "ro"}]}]))
    _refused(work, "duplicate offset 0x0", registers=regs([{"name": "X", "offset": "0x0", "width_bits": 8, "access": "r"}]))
    _refused(work, "whole bytes", registers=regs([{"name": "X", "offset": 1, "width_bits": 12, "access": "r"}]))
    _refused(work, "bad hook", hooks=[{"kind": "value_source", "register": "NOPE", "property": "Temperature"}])
    _refused(work, "bad hook", hooks=[{"kind": "noise", "register": "VAL", "property": "Temperature"}])
    _refused(work, "bus must be", bus="uart")
    for url in ("ftp://example.com/a.pdf", "https://example.com/a b.pdf", "https://example.com/a\nusing X;", "example.com",
                "https://", "https:///a.pdf", "https://[::1/a.pdf", "https://example.com/a\x00.pdf", 0, [], False):
        _refused(work, "datasheet", datasheet=url)
    for page in (0, -3, "16", 1.0, True):
        _refused(work, "page must be", registers=[{"name": "VAL", "offset": 0, "width_bits": 8, "access": "r", "page": page}])
    _refused(work, "bad strap", straps=[{"pin": "A0", "add": {"HIGH": 1}}])
    _refused(work, "bad strap", straps=[{"pin": "A0", "add": {"VCC": "1"}}])
    _refused(work, "bad strap", straps=[{"add": {"VCC": 1}}])
    _refused(work, "straps are for i2c", bus="spi", straps=[{"pin": "A0", "add": {"VCC": 1}}])
    _refused(work, "one line", part="LM\n75")
    _refused(work, "7-bit", i2c_address="0x80")
    (work / "list.json").write_text("[]", encoding="utf-8")
    try:
        stub.load(str(work / "list.json"))
    except ValueError as e:
        assert "JSON object" in str(e), e
    else:
        raise AssertionError("accepted a JSON list as a table")


def test_a_good_table_loads_with_defaults(work):
    """Catches: hex strings left as text, registers not sorted by offset, defaults missing, a null
    datasheet or a register's page refused."""
    t = stub.load(_table(work, registers=[{"name": "B", "offset": "0x10", "width_bits": 8, "access": "rw"},
                                          {"name": "A", "offset": 2, "width_bits": 16, "reset": "0xBEEF", "access": "r"}]))
    assert [(r["name"], r["offset"], r["reset"]) for r in t["registers"]] == [("A", 2, 0xBEEF), ("B", 0x10, 0)]
    assert t["byte_order"] == "big" and t["auto_increment"] is True and t["datasheet"] == ""
    t = stub.load(_table(work, "p", datasheet=None, registers=[{"name": "A", "offset": 0, "width_bits": 8, "access": "r", "page": 7}]))
    assert t["datasheet"] == "" and t["registers"][0]["page"] == 7


# ---------------------------------------------------------------------------- generated code
def test_generated_cs_has_each_register_row(work):
    """The C# model lists every register with its offset, size in bytes, reset and masks, and the
    value hook as a property scaled into its register. Catches: a register dropped, bytes counted
    in bits, masks or reset of another register, the hook's scale or shift lost, the wrong bus
    interface (an I2C part declared as SPI never attaches to an I2C controller)."""
    t = stub.load(_table(work, byte_order="little", auto_increment=False,
                         hooks=[{"kind": "value_source", "register": "VAL", "property": "Pressure",
                                 "counts_per_unit": 4, "shift": 2, "default": 1.5}]))
    cs = stub.gen_cs(t, stub.class_name(t))
    assert 'new Reg { Name = "VAL", Offset = 0x0, Bytes = 2, Reset = 0x1234, ReadMask = 0xFFFF, WriteMask = 0x0, W1cMask = 0x0 }' in cs, cs
    assert 'new Reg { Name = "CFG", Offset = 0x1, Bytes = 1, Reset = 0x5, ReadMask = 0xFF, WriteMask = 0xFF, W1cMask = 0x0 }' in cs, cs
    assert cs.count("new Reg {") == 2
    assert "public class DEMO7Stub : II2CPeripheral" in cs and "namespace Antmicro.Renode.Peripherals.I2C" in cs
    assert "private const bool BigEndian = false;" in cs and "private const bool AutoIncrement = false;" in cs
    assert "public double Pressure { get; set; } = 1.5;" in cs, cs
    assert "Find(0x0).Source = () => (ulong)(((long)Math.Round(Pressure * 4.0)) << 2) & 0xFFFFUL;" in cs, cs
    spi = stub.load(_table(work, "s", bus="spi", spi_read_bit=0x01, spi_addr_mask=0xFE))
    cs = stub.gen_cs(spi, stub.class_name(spi))
    assert "public class DEMO7Stub : ISPIPeripheral" in cs and "public byte Transmit(byte data)" in cs
    assert "SpiReadBit = 0x1;" in cs and "SpiAddrMask = 0xFE;" in cs, cs


class _Request:
    """The request object Renode hands a Python.PythonPeripheral script."""

    def __init__(self, kind, offset=0, value=0):
        self.IsInit, self.IsRead, self.IsWrite = kind == "init", kind == "read", kind == "write"
        self.Offset, self.Value = offset, value


def test_generated_python_mmio_behaves_as_its_masks(work):
    """The MMIO model's rows hold each register, and run as Renode runs it (one script, state kept
    between requests) it reads reset values, ignores writes to read-only bits, clears w1c bits
    written as 1, and reads write-only registers as 0. Catches: w1c bits set instead of cleared,
    a write leaking into read-only bits, a write-only register readable."""
    path = _table(work, part="BLK", bus="mmio", mmio_size=64, registers=[
        {"name": "ID", "offset": 0, "width_bits": 32, "reset": "0xDEADBEEF", "access": "r"},
        {"name": "ST", "offset": 4, "width_bits": 32, "reset": "0xFF", "access": "w1c"},
        {"name": "MIX", "offset": 8, "width_bits": 32, "reset": "0x300", "access": "rw",
         "fields": [{"name": "EN", "lsb": 0, "width": 8, "access": "rw"}, {"name": "VER", "lsb": 8, "width": 8, "access": "r"}]},
        {"name": "DATA", "offset": 12, "width_bits": 32, "access": "w"}])
    t = stub.load(path)
    code = stub.gen_mmio(t)
    assert "    0x0: ('ID', 32, 0xDEADBEEF, 0xFFFFFFFF, 0x0, 0x0)," in code, code
    assert "    0x4: ('ST', 32, 0xFF, 0xFFFFFFFF, 0x0, 0xFFFFFFFF)," in code, code
    assert "    0x8: ('MIX', 32, 0x300, 0xFFFF, 0xFF, 0x0)," in code, code
    env = {}

    def run(kind, offset=0, value=0):
        env["request"] = _Request(kind, offset, value)
        exec(code, env)                                          # noqa: S102  (code we generated)
        return env["request"].Value

    run("init")
    assert [run("read", o) for o in (0, 4, 8, 12, 0x20)] == [0xDEADBEEF, 0xFF, 0x300, 0, 0]
    run("write", 0, 0)
    run("write", 4, 0x0F)
    run("write", 8, 0xFFFF)
    run("write", 12, 0xAA)
    assert [run("read", o) for o in (0, 4, 8, 12)] == [0xDEADBEEF, 0xF0, 0x3FF, 0]


def test_repl_snippet_places_the_model_on_its_bus(work):
    """generate's .repl line: an I2C part at its address on the given controller (i2c1 if none), an
    SPI part at its chip select (none for a controller with no registration point), an MMIO block
    at its base with its size and script. Catches: the address in decimal, a stray space after
    an SPI parent (a .repl syntax error), the MMIO size or script path lost."""
    out = work / "out"

    def repl(path, at=None):
        return Path(stub.generate(path, str(out), at)["repl"]).read_text(encoding="utf-8")

    assert repl(_table(work)) == "demo7: I2C.DEMO7Stub @ i2c1 0x4A\n"
    assert repl(_table(work), "i2c3") == "demo7: I2C.DEMO7Stub @ i2c3 0x4A\n"
    assert repl(_table(work, "s0", bus="spi", spi_cs=0), "spi2") == "demo7: SPI.DEMO7Stub @ spi2 0\n"
    assert repl(_table(work, "sn", bus="spi")) == "demo7: SPI.DEMO7Stub @ spi1\n"
    g = stub.generate(_table(work, "m", part="BLK", bus="mmio", mmio_size=64), str(out), hex(MMIO_BASE))
    text = Path(g["repl"]).read_text(encoding="utf-8")
    assert text.startswith("blk: Python.PythonPeripheral @ sysbus <0x50000000, +0x40>\n    size: 0x40\n"), text
    assert f'filename: "{Path(g["code"]).as_posix()}"' in text and g["include"] is None, text


def test_datasheet_link_is_carried_into_the_code(work):
    """A table's datasheet URL heads the generated C# and Python and comes back from generate;
    without one there is no Datasheet line. Catches: the link dropped, or an empty 'Datasheet:'
    line pointing nowhere."""
    out = work / "out"
    g = stub.generate(_table(work, datasheet=URL), str(out))
    assert g["datasheet"] == URL and f"// Datasheet: {URL}\n" in Path(g["code"]).read_text(encoding="utf-8")
    g = stub.generate(_table(work, "m", part="BLK", bus="mmio", datasheet=URL), str(out), 0)
    assert f"# Datasheet: {URL}\n" in Path(g["code"]).read_text(encoding="utf-8")
    g = stub.generate(_table(work, "n"), str(out))
    assert g["datasheet"] == "" and "Datasheet" not in Path(g["code"]).read_text(encoding="utf-8")


def test_stub_runs_as_a_standard_library_script(work):
    """python -I modelgen/gen/stub.py table out parent writes the model and prints its paths, with
    no package installed (-I: no site-packages, no current folder). Catches: the wrapper importing
    the kicad_mcp package (KiCad, MCP) instead of loading the generator by path."""
    r = subprocess.run([sys.executable, "-I", "-S", str(STUB_SCRIPT), _table(work), str(work / "cli"), "i2c2"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    g = json.loads(r.stdout)
    assert Path(g["include"]).name == "DEMO7Stub.cs" and Path(g["include"]).is_file(), g
    assert Path(g["repl"]).read_text(encoding="utf-8") == "demo7: I2C.DEMO7Stub @ i2c2 0x4A\n"
