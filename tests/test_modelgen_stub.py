"""A register table written from a datasheet becomes a Renode model whose registers read, write and
clear exactly as the table says, at the place on the bus the table gives.

The generator (kicad_mcp/datasheets/renode_stub.py, run as modelgen/gen/stub.py) turns each register's
access, or its fields' accesses, into three masks; a wrong mask is a model that silently lets
firmware write a read-only register or never clears a status bit. These tests check the masks,
the table checks that refuse a bad table, the register rows of the generated C# and Python, every
access kind against a bit-by-bit reference (the Python model as Renode runs it, and both models in
headless Renode), the .repl snippet, and the datasheet link (modelgen/run/stub/verify.py and
tests/test_firmware.py also run generated models in Renode).
"""
from __future__ import annotations

import contextlib
import io
import json
import random
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STUB_SCRIPT = ROOT / "modelgen" / "gen" / "stub.py"
if str(STUB_SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(STUB_SCRIPT.parent))
import stub  # noqa: E402  (the command-line wrapper; it loads kicad_mcp/datasheets/renode_stub.py by path)
from quality import properties as P  # noqa: E402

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
    """{action: mask} per whole-register access, written out here rather than read from the
    generator's own ACCESS table. Catches: a write-only register made readable, a w1c register made
    plainly writable (a write would set bits instead of clearing), a w1s / w0c / wclr / rclr kind
    mapped to the wrong action, a kind that is not readable though the datasheet reads it."""
    want = {"r": {"read": 0xFF}, "w": {"write": 0xFF}, "rw": {"read": 0xFF, "write": 0xFF}}
    want.update({k: {"read": 0xFF, k: 0xFF} for k in ("w1c", "w1s", "w1t", "w0c", "w0s", "w0t", "wclr", "wset", "rclr", "rset")})
    assert set(want) == set(stub.ACCESS), sorted(stub.ACCESS)
    for acc, masks in want.items():
        assert stub.masks(_reg(acc)) == masks, (acc, stub.masks(_reg(acc)))


def test_field_accesses_override_the_register_and_stay_in_width():
    """Fields set the masks bit by bit (rw 3:0, r 7:4, w1c 9:8, w 15:12); bits no field covers read
    as 0 and ignore writes; a field running past the register is cut at its width. Catches: the
    register's own access used when it has fields, a field shifted by the wrong lsb, w1c bits not
    readable, masks wider than the register."""
    r = _reg("rw", 16, [(0, 4, "rw"), (4, 4, "r"), (8, 2, "w1c"), (12, 4, "w")])
    assert stub.masks(r) == {"read": 0x03FF, "write": 0xF00F, "w1c": 0x0300}, stub.masks(r)
    assert stub.masks(_reg("r", 8, [(4, 8, "rw")])) == {"read": 0xF0, "write": 0xF0}


# what one bit of each access kind does, bit by bit and independent of the generator's masks:
# write(old bit, written bit) -> new bit; a read returns the bit if readable, then READ_AFTER sets it
WRITE_BIT = {"r": lambda o, b: o, "rclr": lambda o, b: o, "rset": lambda o, b: o, None: lambda o, b: o,
             "w": lambda o, b: b, "rw": lambda o, b: b, "w1c": lambda o, b: 0 if b else o, "w1s": lambda o, b: 1 if b else o,
             "w1t": lambda o, b: o ^ b, "w0c": lambda o, b: o if b else 0, "w0s": lambda o, b: o if b else 1,
             "w0t": lambda o, b: o ^ (1 - b), "wclr": lambda o, b: 0, "wset": lambda o, b: 1}
READ_AFTER = {"rclr": 0, "rset": 1}
UNREADABLE = (None, "w")


def _bits_reference(case):
    """What each read of case's register returns, by WRITE_BIT / READ_AFTER bit by bit; a register with no fields is all of
    the register's own kind, here read-only."""
    kinds, val, out = case["kinds"], case["reset"], []
    if not case["fields"]:
        kinds = ["r"] * case["width"]
    for op, v in case["ops"]:
        bits = [(val >> i) & 1 for i in range(len(kinds))]
        if op == "w":
            bits = [WRITE_BIT[k](o, (v >> i) & 1) for i, (k, o) in enumerate(zip(kinds, bits))]
        else:
            out.append(sum(b << i for i, (k, b) in enumerate(zip(kinds, bits)) if k not in UNREADABLE))
            bits = [READ_AFTER.get(k, b) for k, b in zip(kinds, bits)]
        val = sum(b << i for i, b in enumerate(bits))
    return out


def _gen_register(rng, width=None):
    """A register of fields of random access kinds (some bits in no field), a reset value and a
    sequence of writes and reads; kinds[i] is bit i's kind (None: no field)."""
    width = width or rng.choice((8, 16))
    fields, kinds, lsb = [], [None] * width, 0
    while lsb < width:
        w = rng.randint(1, min(4, width - lsb))
        if rng.random() < 0.85:
            k = rng.choice(sorted(stub.ACCESS))
            fields.append({"name": f"F{lsb}", "lsb": lsb, "width": w, "access": k})
            kinds[lsb:lsb + w] = [k] * w
        lsb += w
    ops = [("w", rng.getrandbits(width)) if rng.random() < 0.5 else ("r", 0) for _ in range(rng.randint(2, 8))] + [("r", 0)]
    return {"width": width, "fields": fields, "kinds": kinds, "reset": rng.getrandbits(width), "ops": ops}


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
    level -> number tables (or whose aliases are one string, which would read as one alias per
    letter), an I2C address past 7 bits or not a whole number (72.9 cut to 72 attaches the model
    where the part is not), a file that is not a table at all, a register, field or hook that is
    not an object (an AttributeError that the export does not report as a bad table), a register
    with no access or width (a KeyError), a no_pages that gives no reason."""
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
    for addr in (72.9, "0x4A.8", True, None):
        _refused(work, "i2c_address", i2c_address=addr)
    _refused(work, "bad strap", straps=[{"pin": "A0", "add": {"VCC": 1}, "aliases": "A0"}])
    _refused(work, "straps must be a list", straps={"pin": "A0", "add": {"VCC": 1}})
    for bad in ("VAL", ["VAL"], [5], None):
        _refused(work, "registers must be a list of objects", registers=bad)
    _refused(work, "X: fields must be a list of objects", registers=regs([{"name": "X", "offset": 1, "width_bits": 8,
                                                                          "access": "r", "fields": ["A"]}]))
    _refused(work, "X: fields must be a list", registers=regs([{"name": "X", "offset": 1, "width_bits": 8, "access": "r",
                                                               "fields": {"name": "A"}}]))
    for hooks in ([5], ["Temperature"], {"kind": "value_source"}, None):
        _refused(work, "hooks must be a list of objects", hooks=hooks)
    for why in ("", "  ", 5):
        _refused(work, "no_pages", no_pages=why)
    _refused(work, "bad access None", registers=[{"name": "VAL", "offset": 0, "width_bits": 8}])
    _refused(work, "width_bits", registers=[{"name": "VAL", "offset": 0, "access": "r"}])


def test_tables_that_would_make_broken_or_unreachable_code_are_refused(work):
    """Every value the generator writes into C# or Python, or that decides whether firmware can
    reach a register, is checked: a refused table names what is wrong. Catches: a register name
    with a quote pasted into a C# string literal (a third-party table injecting code Renode
    compiles), a hook property that is not a C# identifier, clashes with a name the generated class
    uses (Math, Find, BigEndian ...: each loaded and then failed to compile, CS0102 / CS0176) or its
    class name or another hook, or a scale or default that is not finite (nan is not C#) or an int
    too large for a double (10**400 raised OverflowError in the generator); a zero-width or 72-bit
    register; a field wider than its register or running past its top bit (it was cut silently); a
    negative
    offset written as 0x-1; an I2C offset past the one-byte pointer, an SPI offset outside
    spi_addr_mask (no command byte reaches it), an MMIO register past mmio_size; a reset value
    wider than its register; overlapping or misplaced fields; an SPI read bit inside the address
    bits; a part whose class name would start with a digit; part numbers that are not a list."""
    reg = lambda **k: [dict({"name": "VAL", "offset": 0, "width_bits": 8, "access": "r"}, **k)]  # noqa: E731
    hook = lambda **k: [dict({"kind": "value_source", "register": "VAL", "property": "Temperature"}, **k)]  # noqa: E731
    for name in ('A"; System.Environment.Exit(1); //', "A\\B", "1ST", "", None, "A B"):
        _refused(work, "register name", registers=reg(name=name))
    _refused(work, "register name", registers=reg() + reg(offset=1))                     # two named VAL
    for width in (0, -8, 72, "0x48", 8.0, True):
        _refused(work, "width_bits", registers=reg(width_bits=width))
    for off in (-1, "0x-1", "-0x1", 0x100, "x", None):
        _refused(work, "offset", registers=reg(offset=off))
    _refused(work, "offset", bus="spi", registers=reg(offset=0x80))                       # past spi_addr_mask 0x7F
    _refused(work, "outside spi_addr_mask", bus="spi", spi_addr_mask=0x3E, registers=reg(offset=1))
    _refused(work, "offset", bus="mmio", mmio_size=8, registers=reg(offset=8))
    _refused(work, "offset", bus="mmio", mmio_size=8, registers=reg(offset=6, width_bits=32))
    for reset in (0x100, -1, "0x1FF"):
        _refused(work, "reset", registers=reg(reset=reset))
    for prop in ('T"x', "temperature", "Reset", "Pointer", "Read", "int", "", 5, None, "Math", "Find", "Reg",
                 "EndTransaction", "Advance", "BigEndian", "Current", "Shift", "DEMO7Stub"):
        _refused(work, "hook property", hooks=hook(property=prop))
    for big in (10 ** 400, -(10 ** 400)):
        _refused(work, "counts_per_unit", hooks=hook(counts_per_unit=big))
        _refused(work, "default", hooks=hook(default=big))
    _refused(work, "hook property", hooks=hook() + hook())
    _refused(work, "counts_per_unit", hooks=hook(counts_per_unit=float("nan")))
    _refused(work, "counts_per_unit", hooks=hook(counts_per_unit="2"))
    _refused(work, "default", hooks=hook(default=float("inf")))
    _refused(work, "shift", hooks=hook(shift=16))                                        # VAL is 16 bits
    _refused(work, "shift", hooks=hook(shift=-1))
    _refused(work, "overlaps", registers=reg(fields=[{"name": "A", "lsb": 0, "width": 4, "access": "r"},
                                                      {"name": "B", "lsb": 3, "width": 2, "access": "rw"}]))
    _refused(work, "lsb", registers=reg(fields=[{"name": "A", "lsb": -1, "width": 4, "access": "r"}]))
    _refused(work, "lsb", registers=reg(fields=[{"name": "A", "lsb": 8, "width": 1, "access": "r"}]))
    _refused(work, "width", registers=reg(fields=[{"name": "A", "lsb": 0, "width": 0, "access": "r"}]))
    _refused(work, "VAL.A: width", registers=reg(fields=[{"name": "A", "lsb": 0, "width": 9, "access": "r"}]))
    _refused(work, "VAL.A: bits 4..11 run past its 8-bit register",
             registers=reg(fields=[{"name": "A", "lsb": 4, "width": 8, "access": "r"}]))
    _refused(work, "overlaps spi_addr_mask", bus="spi", spi_read_bit=0x40, spi_addr_mask=0x7F)
    _refused(work, "spi_read_bit", bus="spi", spi_read_bit=0x100)
    _refused(work, "spi_cs", bus="spi", spi_cs=-1)
    _refused(work, "unmapped_read", unmapped_read=0x100)
    _refused(work, "mmio_size", bus="mmio", mmio_size=0)
    _refused(work, "byte_order", byte_order="middle")
    _refused(work, "byte_order", auto_increment="yes")
    _refused(work, "starting with a letter", part="75LM")
    _refused(work, "starting with a letter", part="  ")
    for key, v in (("parts", "LM75"), ("parts", []), ("parts", [""]), ("order_codes", [1]), ("order_codes", None)):
        _refused(work, key, **{key: v})
    t = stub.load(_table(work, "ok", bus="spi", spi_cs="0x1", registers=reg(offset=0x7F, reset=0xFF)))
    assert (t["spi_cs"], t["parts"], t["order_codes"]) == (1, ["DEMO7"], []), t
    (work / "list.json").write_text("[]", encoding="utf-8")
    try:
        stub.load(str(work / "list.json"))
    except ValueError as e:
        assert "JSON object" in str(e), e
    else:
        raise AssertionError("accepted a JSON list as a table")


def test_every_name_the_generated_class_uses_is_reserved(work):
    """Every identifier in the generated C# of an I2C and an SPI table with a hook (code outside
    comments and strings), other than the class's own name and the hook's property, is in RESERVED,
    so no hook property can clash with it. RESERVED is read from the templates; this reads the
    generated code instead. Catches: a template name left out of RESERVED (a hook named like it
    loads, then does not compile and leaves Renode at the monitor prompt), the fillers of a template
    (the interface, the mask fields) not counted."""
    hook = [{"kind": "value_source", "register": "VAL", "property": "Pressure"}]
    for bus in ("i2c", "spi"):
        t = stub.load(_table(work, bus, bus=bus, hooks=hook))
        cls = stub.class_name(t)
        names = {n for n in stub._identifiers(stub.gen_cs(t, cls)) if n[0].isupper()} - {cls, "Pressure"}
        assert names and names <= stub.RESERVED, sorted(names - stub.RESERVED)


def test_a_good_table_loads_with_defaults(work):
    """Catches: hex strings left as text, registers not sorted by offset, defaults missing, a null
    datasheet or a register's page refused."""
    t = stub.load(_table(work, registers=[{"name": "B", "offset": "0x10", "width_bits": 8, "access": "rw"},
                                          {"name": "A", "offset": 2, "width_bits": 16, "reset": "0xBEEF", "access": "r"}]))
    assert [(r["name"], r["offset"], r["reset"]) for r in t["registers"]] == [("A", 2, 0xBEEF), ("B", 0x10, 0)]
    assert t["byte_order"] == "big" and t["auto_increment"] is True and t["datasheet"] == ""
    t = stub.load(_table(work, "p", datasheet=None, registers=[{"name": "A", "offset": 0, "width_bits": 8, "access": "r", "page": 7}]))
    assert t["datasheet"] == "" and t["registers"][0]["page"] == 7 and t["i2c_address"] == 0x4A and t["hooks"] == []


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
    assert 'new Reg { Name = "VAL", Offset = 0x0, Bytes = 2, Reset = 0x1234, ReadMask = 0xFFFF }' in cs, cs
    assert 'new Reg { Name = "CFG", Offset = 0x1, Bytes = 1, Reset = 0x5, ReadMask = 0xFF, WriteMask = 0xFF }' in cs, cs
    assert cs.count("new Reg {") == 2
    assert "public class DEMO7Stub : II2CPeripheral" in cs and "namespace Antmicro.Renode.Peripherals.I2C" in cs
    assert "private const bool BigEndian = false;" in cs and "private const bool AutoIncrement = false;" in cs
    assert "public double Pressure { get; set; } = 1.5;" in cs, cs
    assert "Find(0x0).Source = () => (ulong)(((long)Math.Round(Pressure * 4.0)) << 2) & 0xFFFFUL;" in cs, cs
    spi = stub.load(_table(work, "s", bus="spi", spi_read_bit=0x01, spi_addr_mask=0xFE,
                           registers=[{"name": "A", "offset": 0, "width_bits": 8, "access": "r"},
                                      {"name": "B", "offset": 2, "width_bits": 8, "access": "w1s"}]))
    cs = stub.gen_cs(spi, stub.class_name(spi))
    assert "public class DEMO7Stub : ISPIPeripheral" in cs and "public byte Transmit(byte data)" in cs
    assert "SpiReadBit = 0x1;" in cs and "SpiAddrMask = 0xFE;" in cs, cs
    assert 'new Reg { Name = "B", Offset = 0x2, Bytes = 1, Reset = 0x0, ReadMask = 0xFF, W1sMask = 0xFF }' in cs, cs


class _Request:
    """The request object Renode hands a Python.PythonPeripheral script."""

    def __init__(self, kind, offset=0, value=0):
        self.IsInit, self.IsRead, self.IsWrite = kind == "init", kind == "read", kind == "write"
        self.Offset, self.Value = offset, value


def _python_model(code):
    """run(kind, offset, value): one request to the generated MMIO script, its state kept between
    calls as Renode keeps it."""
    env = {}

    def run(kind, offset=0, value=0):
        env["request"] = _Request(kind, offset, value)
        exec(code, env)                                          # noqa: S102  (code we generated)
        return env["request"].Value
    return run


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
    assert "    0x0: ('ID', 32, 0xDEADBEEF, {'read': 0xFFFFFFFF})," in code, code
    assert "    0x4: ('ST', 32, 0xFF, {'read': 0xFFFFFFFF, 'w1c': 0xFFFFFFFF})," in code, code
    assert "    0x8: ('MIX', 32, 0x300, {'read': 0xFFFF, 'write': 0xFF})," in code, code
    run = _python_model(code)
    run("init")
    assert [run("read", o) for o in (0, 4, 8, 12, 0x20)] == [0xDEADBEEF, 0xFF, 0x300, 0, 0]
    run("write", 0, 0)
    run("write", 4, 0x0F)
    run("write", 8, 0xFFFF)
    run("write", 12, 0xAA)
    assert [run("read", o) for o in (0, 4, 8, 12)] == [0xDEADBEEF, 0xF0, 0x3FF, 0]


def test_an_mmio_table_with_hooks_warns_that_they_are_dropped(work):
    """The Python MMIO model has no properties to set, so a hook in an MMIO table is not generated
    and a warning says so. Catches: a hook dropped without a word (the table's author expects to
    set the value), or the warning given for an MMIO table without hooks."""
    for hooks, warned in (([{"kind": "value_source", "register": "VAL", "property": "Level"}], True), ([], False)):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = stub.gen_mmio(stub.load(_table(work, "h", bus="mmio", hooks=hooks)))
        assert ("hooks are not supported for mmio" in err.getvalue()) is warned and "Level" not in code, err.getvalue()


def test_every_access_kind_reads_and_writes_as_its_bits_say(work):
    """For random registers made of fields of every access kind, the generated MMIO model answers a
    random run of writes and reads exactly as a bit-by-bit reference of each kind (WRITE_BIT,
    READ_AFTER) does. Catches: w1s / w0c / w0t / wclr / wset / rclr / rset applied to the wrong
    bits, a write-0 action taken on bits outside the register, a read side effect not kept, a
    field's action leaking into its neighbours or into bits in no field."""
    n = [0]

    def model(case):
        n[0] += 1
        regs = [{"name": "R", "offset": 0, "width_bits": case["width"], "reset": case["reset"], "access": "r",
                 "fields": case["fields"]}]
        run = _python_model(stub.gen_mmio(stub.load(_table(work, f"k{n[0]}", part="K", bus="mmio", registers=regs))))
        run("init")
        reads = []
        for op, v in case["ops"]:
            if op == "w":
                run("write", 0, v)
            else:
                reads.append(run("read", 0))
        return reads

    P.matches_reference(model, _bits_reference, _gen_register, seeds=range(300))


RENODE_REGS = 10                    # random registers per bus in the one Renode session
RENODE_TIMEOUT_S = 300
MARK, END = "@@", "@@-"


def _renode_session(work, cases):
    """Generate an I2C table and an MMIO table holding one register per case, run every case's
    writes and reads in one headless Renode session, and return {(bus, i): [values read]}."""
    sys.path.insert(0, str(STUB_SCRIPT.parent))
    from common import renode_cmd, renode_root
    regs = [{"name": f"R{i}", "offset": i, "width_bits": c["width"], "reset": c["reset"], "access": "r", "fields": c["fields"]}
            for i, c in enumerate(cases)]
    i2c = stub.generate(_table(work, "kinds_i2c", part="KINDS", auto_increment=False, registers=regs), str(work), "i2c1")
    mmio = stub.generate(_table(work, "kinds_mmio", part="KINDSM", bus="mmio", mmio_size=4 * len(cases),
                                registers=[dict(r, offset=4 * r["offset"]) for r in regs]), str(work), hex(MMIO_BASE))
    dev = "sysbus.i2c1." + i2c["instance"]
    lines = ["include @" + Path(i2c["include"]).as_posix(), "mach create", "logLevel 3",
             "machine LoadPlatformDescription @platforms/cpus/stm32f4.repl"]
    lines += ["machine LoadPlatformDescription @" + Path(g["repl"]).as_posix() for g in (i2c, mmio)]
    for i, c in enumerate(cases):
        n = c["width"] // 8
        for k, (op, v) in enumerate(c["ops"]):
            data = ", ".join("0x%02X" % b for b in v.to_bytes(n, "big"))
            mark = ['echo "%si2c.%d.%d"' % (MARK, i, k)]
            lines += ([f"{dev} Write [0x{i:02X}, {data}]"] if op == "w" else
                      [f"{dev} Write [0x{i:02X}]", f"{dev} FinishTransmission"] + mark + [f"{dev} Read {n}", f'echo "{END}"'])
            lines.append(f"{dev} FinishTransmission")
            addr = MMIO_BASE + 4 * i
            lines += ([f"sysbus WriteDoubleWord 0x{addr:X} 0x{v:X}"] if op == "w" else
                      ['echo "%smmio.%d.%d"' % (MARK, i, k), f"sysbus ReadDoubleWord 0x{addr:X}", f'echo "{END}"'])
    script = work / "kinds.resc"
    script.write_text("\n".join(lines + ["quit"]) + "\n", encoding="utf-8")
    root = renode_root()
    p = subprocess.run(renode_cmd(root) + ["--disable-gui", "--console", "--plain", "-e", "include @" + script.as_posix()],
                       cwd=root, capture_output=True, text=True, timeout=RENODE_TIMEOUT_S)
    log, got, cur = p.stdout + p.stderr, {}, None
    for ln in log.splitlines():
        if END in ln:
            cur = None
        elif MARK in ln:
            bus, i, k = ln.split(MARK)[1].split()[0].split(".")
            cur = got.setdefault((bus, int(i)), {}).setdefault(int(k), [])
        elif cur is not None and not re.search(r"\[(NOISY|DEBUG|INFO|WARNING|ERROR)\]", ln):
            cur += [int(h, 16) for h in re.findall(r"\b0x([0-9A-Fa-f]+)\b", ln)]
    out = {}
    for (bus, i), reads in got.items():                 # I2C: the register's bytes, high byte first
        out[(bus, i)] = [int.from_bytes(bytes(b), "big") if bus == "i2c" else b[0] for _, b in sorted(reads.items())]
    return out, log


def test_every_access_kind_behaves_in_renode(work):
    """The same random registers of every access kind, as a compiled C# I2C model and as a Python
    MMIO model in headless Renode, answer their writes and reads as the bit-by-bit reference says.
    Catches: C# that does not compile, a C# write or read path that differs from the Python one
    (both are checked against the same reference), a read side effect (rclr / rset) applied per
    byte instead of once per register read, a w0 action reaching bits through the byte packing."""
    rng = random.Random(1)
    cases = [_gen_register(rng, 16 if i % 2 else 8) for i in range(RENODE_REGS)]
    assert {k for c in cases for k in c["kinds"]} >= set(stub.ACCESS), "the registers miss an access kind"
    got, log = _renode_session(work, cases)
    bad = [f"{bus} R{i} {c['fields']} ops {c['ops']}: got {got.get((bus, i))}, reference {_bits_reference(c)}"
           for i, c in enumerate(cases) for bus in ("i2c", "mmio") if got.get((bus, i)) != _bits_reference(c)]
    assert not bad, "\n".join(bad) + "\n" + log[-3000:]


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
    the kicad_mcp package (KiCad, MCP) instead of loading the generator by path; run with too few
    arguments, the script printing nothing (or a traceback) instead of its usage."""
    r = subprocess.run([sys.executable, "-I", "-S", str(STUB_SCRIPT), _table(work), str(work / "cli"), "i2c2"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    g = json.loads(r.stdout)
    assert Path(g["include"]).name == "DEMO7Stub.cs" and Path(g["include"]).is_file(), g
    assert Path(g["repl"]).read_text(encoding="utf-8") == "demo7: I2C.DEMO7Stub @ i2c2 0x4A\n"
    out = io.StringIO()
    with contextlib.redirect_stdout(out):               # the same entry point in this process, for coverage
        stub.main([_table(work), str(work / "cli")])
    assert json.loads(out.getvalue())["repl"] == g["repl"]
    try:
        stub.main([_table(work)])
    except SystemExit as e:
        assert "python -I modelgen/gen/stub.py" in str(e.code), e.code
    else:
        raise AssertionError("ran with no output folder")
