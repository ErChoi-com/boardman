"""Register table -> Renode peripheral model (standard library only, so it also runs as a script).

A register table is JSON written from a part's datasheet:
  part, bus (mmio|i2c|spi), mmio_size | i2c_address,
  registers: [{name, offset, width_bits, reset, access (r|w|rw|w1c), fields?:[{name,lsb,width,access}],
              page?: the datasheet page (1-based, as the PDF counts) the register was read from}]
  optional: datasheet (http(s) URL of the part's datasheet, on the manufacturer's own site: copied into
            the generated code's header and, on a board export, into the part's `attached` entry),
            note (free text: where a value came from if not the datasheet's tables),
            straps (i2c: [{pin, add: {GND|VCC|SDA|SCL: n}, aliases?: [pin names]}], what each address pin
            adds to i2c_address for the level it is tied to, as data/renode_classes.json writes them),
            byte_order (big|little), auto_increment (bool), spi_read_bit, spi_addr_mask, spi_cs,
            unmapped_read, hooks: [{kind: value_source, register, property, counts_per_unit, shift, default}]
Output: <part>_stub.py (mmio, Python.PythonPeripheral) or <Part>Stub.cs (i2c/spi, compiled by Renode at
        load with `include @<Part>Stub.cs`), plus a <part>.repl snippet.
Used by renode_parts / export_renode for board parts with no Renode class (tables in
data/register_tables/), and by modelgen/gen/stub.py, the command-line wrapper:
  python -I modelgen/gen/stub.py table.json outdir [mmio_base | i2c/spi parent]
Verified in Renode by modelgen/run/stub/verify.py.
"""
import json
import os
import re
import sys
from urllib.parse import urlsplit

ACCESS = ("r", "w", "rw", "w1c")
BUSES = ("mmio", "i2c", "spi")
BITS_PER_BYTE = 8
BYTE_MASK = (1 << BITS_PER_BYTE) - 1
DEFAULTS = {
    "byte_order": "big",          # multi-byte register order on serial buses
    "auto_increment": True,        # serial pointer moves to next register after a full register
    "spi_read_bit": 0x80,          # command byte bit that marks a read
    "spi_addr_mask": 0x7F,         # command byte bits holding the register address
    "unmapped_read": 0,            # value returned for unknown offsets
    "mmio_size": 0x100,
}
DEFAULT_PARENT = {"i2c": "i2c1", "spi": "spi1"}  # controller name in most shipped platforms
HOOK_DEFAULTS = {"counts_per_unit": 1.0, "shift": 0, "default": 0.0}
STRAP_LEVELS = ("GND", "VCC", "SDA", "SCL")
MAX_I2C_ADDR = 0x7F                             # 7-bit addressing
DATASHEET_URL = re.compile(r"https?://\S+")   # one token: it is written into a code comment
CLASS_SUFFIX = "Stub"
NAMESPACE = {"i2c": "I2C", "spi": "SPI"}         # Renode peripheral namespace per serial bus


def num(v):
    return int(v, 0) if isinstance(v, str) else int(v)


def masks(reg):
    """Return (read_mask, write_mask, w1c_mask) from register- or field-level access."""
    full = (1 << reg["width_bits"]) - 1
    parts = [(f["access"], ((1 << f["width"]) - 1) << f["lsb"]) for f in reg.get("fields") or []]
    if not parts:
        parts = [(reg["access"], full)]
    r = w = c = 0
    for acc, m in parts:
        if acc not in ACCESS:
            raise ValueError("%s: bad access %r" % (reg["name"], acc))
        if acc in ("r", "rw", "w1c"):
            r |= m
        if acc in ("w", "rw"):
            w |= m
        if acc == "w1c":
            c |= m
    return r & full, w & full, c & full


def _check_straps(t):
    straps = t.get("straps") or []
    if not isinstance(straps, list):
        raise ValueError("straps must be a list")
    for st in straps:
        ok = (isinstance(st, dict) and isinstance(st.get("pin"), str) and isinstance(st.get("add"), dict)
              and st["add"] and all(lv in STRAP_LEVELS and isinstance(v, int) for lv, v in st["add"].items())
              and all(isinstance(a, str) for a in st.get("aliases", [])))
        if not ok:
            raise ValueError("bad strap %r: want {pin, add: {%s: n}, aliases?}" % (st, "|".join(STRAP_LEVELS)))


def _is_url(url):
    """One http(s) URL with a host and no spaces (it is written into a code comment)."""
    if not isinstance(url, str) or not url.isprintable() or not DATASHEET_URL.fullmatch(url):
        return False
    try:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:              # a malformed host, e.g. https://[::1
        return False


def load(path):
    """The table at path, checked, with defaults filled and each register's masks."""
    with open(path, encoding="utf-8") as f:
        t = json.load(f)
    if not isinstance(t, dict):
        raise ValueError("a register table is a JSON object")
    for k, v in DEFAULTS.items():
        t.setdefault(k, v)
    if not isinstance(t.get("part"), str) or not t["part"].strip() or not t["part"].isprintable():
        raise ValueError("part must be a name on one line")
    if t["bus"] not in BUSES:
        raise ValueError("bus must be one of %s" % (BUSES,))
    url = t.get("datasheet")
    if url not in (None, "") and not _is_url(url):
        raise ValueError("datasheet must be an http(s) URL, got %r" % (url,))
    t["datasheet"] = url or ""
    if "i2c_address" in t and not 0 <= num(t["i2c_address"]) <= MAX_I2C_ADDR:
        raise ValueError("i2c_address %r is not a 7-bit address" % (t["i2c_address"],))
    if t.get("straps") and t["bus"] != "i2c":
        raise ValueError("straps are for i2c tables")
    _check_straps(t)
    seen = set()
    for r in t["registers"]:
        r["offset"], r["reset"], r["width_bits"] = num(r["offset"]), num(r.get("reset", 0)), num(r["width_bits"])
        if r["offset"] in seen:
            raise ValueError("duplicate offset 0x%x" % r["offset"])
        seen.add(r["offset"])
        if r["width_bits"] % BITS_PER_BYTE:
            raise ValueError("%s: width must be whole bytes" % r["name"])
        page = r.get("page")
        if page is not None and not (type(page) is int and page >= 1):
            raise ValueError("%s: page must be a page number from 1, got %r" % (r["name"], page))
        r["masks"] = masks(r)
    t["registers"].sort(key=lambda r: r["offset"])
    names = {r["name"] for r in t["registers"]}
    for h in t.get("hooks", []):
        for k, v in HOOK_DEFAULTS.items():
            h.setdefault(k, v)
        if h["kind"] != "value_source" or h["register"] not in names:
            raise ValueError("bad hook %r" % h)
    return t


def ident(s):
    return "".join(c if c.isalnum() else "_" for c in s)


def class_name(t):
    """The generated C# class of an i2c/spi table: LM75B -> LM75BStub."""
    return ident(t["part"]) + CLASS_SUFFIX


def repl_type(t):
    """The type a .repl names the generated i2c/spi peripheral by: I2C.LM75BStub."""
    return "%s.%s" % (NAMESPACE[t["bus"]], class_name(t))


def _header(t, comment):
    lines = ["Generated from the register table of %s by kicad_mcp/renode_stub.py -- do not edit" % t["part"]]
    if t["datasheet"]:
        lines.append("Datasheet: " + t["datasheet"])
    return "".join("%s %s\n" % (comment, ln) for ln in lines)


# ---------------------------------------------------------------- mmio (Python)
def gen_mmio(t):
    if t.get("hooks"):
        print("warning: hooks are not supported for mmio stubs (Python peripheral has no properties)", file=sys.stderr)
    rows = "\n".join("    0x%X: (%r, %d, 0x%X, 0x%X, 0x%X, 0x%X)," % ((r["offset"], r["name"], r["width_bits"], r["reset"]) + r["masks"])
                     for r in t["registers"])
    return '''%(header)s# offset: (name, width_bits, reset, read_mask, write_mask, w1c_mask)
REGS = {
%(rows)s
}
UNMAPPED_READ = 0x%(unm)X
if request.IsInit:
    state = dict((o, REGS[o][2]) for o in REGS)
elif request.IsRead:
    o = request.Offset
    request.Value = (state[o] & REGS[o][3]) if o in REGS else UNMAPPED_READ
elif request.IsWrite:
    o = request.Offset
    if o in REGS:
        name, width, reset, rmask, wmask, cmask = REGS[o]
        v = request.Value
        state[o] = ((state[o] & ~wmask) | (v & wmask)) & ~(v & cmask)
''' % {"header": _header(t, "#"), "rows": rows, "unm": t["unmapped_read"]}


# ---------------------------------------------------------------- i2c/spi (C#)
CS = r'''%(header)susing System;
using System.Collections.Generic;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.%(ns)s;

namespace Antmicro.Renode.Peripherals.%(ns)s
{
    public class %(cls)s : %(iface)s
    {
        private const bool BigEndian = %(big)s;
        private const bool AutoIncrement = %(autoinc)s;
        private const byte SpiReadBit = 0x%(rbit)X;
        private const byte SpiAddrMask = 0x%(amask)X;
        private const byte UnmappedRead = 0x%(unm)X;
        private const int BitsPerByte = %(bpb)d;

        private class Reg
        {
            public string Name; public long Offset; public int Bytes; public ulong Reset, ReadMask, WriteMask, W1cMask, Value;
            public Func<ulong> Source;
        }

        public %(cls)s()
        {
            regs = new List<Reg>
            {
%(regs)s
            };
%(hookinit)s            Reset();
        }

%(props)s
        public void Reset()
        {
            foreach(var r in regs) { r.Value = r.Reset; }
            pointer = regs.Count > 0 ? regs[0].Offset : 0;
            EndTransaction();
        }

        // ---- register backdoor for monitor/tests (bypasses access masks) ----
        public ulong PeekRegister(long offset) { var r = Find(offset); return r == null ? 0 : Current(r); }
        public void PokeRegister(long offset, ulong value) { var r = Find(offset); if(r != null) { r.Value = value; } }
        public long Pointer { get { return pointer; } }

%(busapi)s

        public void FinishTransmission() { EndTransaction(); }

        private void EndTransaction()
        {
            if(byteIndex != 0 && writing) { this.Log(LogLevel.Warning, "partial register write discarded at 0x{0:X}", pointer); }
            byteIndex = 0; pending = 0; addressed = false; writing = false; command = false;
        }

        private Reg Find(long offset) { return regs.FirstOrDefault(r => r.Offset == offset); }
        private ulong Current(Reg r) { return r.Source != null ? r.Source() : r.Value; }
        private int Shift(Reg r, int idx) { return BitsPerByte * (BigEndian ? r.Bytes - 1 - idx : idx); }

        private void Advance()
        {
            byteIndex = 0; pending = 0;
            if(!AutoIncrement) { return; }
            var next = regs.FirstOrDefault(r => r.Offset > pointer);
            pointer = (next ?? regs[0]).Offset;
        }

        private byte ReadByte()
        {
            var r = Find(pointer);
            if(r == null) { this.Log(LogLevel.Warning, "read of unmapped register 0x{0:X}", pointer); return UnmappedRead; }
            writing = false;
            if(byteIndex == 0) { latched = Current(r) & r.ReadMask; }
            var b = (byte)(latched >> Shift(r, byteIndex));
            if(++byteIndex == r.Bytes) { Advance(); }
            return b;
        }

        private void WriteByte(byte b)
        {
            var r = Find(pointer);
            if(r == null) { this.Log(LogLevel.Warning, "write 0x{0:X2} to unmapped register 0x{1:X}", b, pointer); return; }
            writing = true;
            pending |= (ulong)b << Shift(r, byteIndex);
            if(++byteIndex < r.Bytes) { return; }
            if(r.WriteMask == 0 && r.W1cMask == 0) { this.Log(LogLevel.Warning, "write to read-only {0} ignored", r.Name); }
            r.Value = ((r.Value & ~r.WriteMask) | (pending & r.WriteMask)) & ~(pending & r.W1cMask);
            Advance();
        }

        private readonly List<Reg> regs;
        private long pointer;
        private int byteIndex;
        private ulong pending, latched;
        private bool addressed, writing, command, spiRead;
    }
}
'''

I2C_API = r'''        // first written byte of a transaction selects the register; further bytes write it
        public void Write(byte[] data)
        {
            foreach(var b in data)
            {
                if(!addressed) { pointer = b; byteIndex = 0; pending = 0; addressed = true; continue; }
                WriteByte(b);
            }
        }

        public byte[] Read(int count = 1)
        {
            var result = new byte[count];
            for(var i = 0; i < count; i++) { result[i] = ReadByte(); }
            return result;
        }'''

SPI_API = r'''        // first byte of a transfer is the command: address | read bit; further bytes read or write
        public byte Transmit(byte data)
        {
            if(!command)
            {
                command = true; spiRead = (data & SpiReadBit) != 0; pointer = data & SpiAddrMask; byteIndex = 0; pending = 0;
                return 0;
            }
            if(spiRead) { return ReadByte(); }
            WriteByte(data);
            return 0;
        }'''


def gen_cs(t, cls):
    bus = t["bus"]
    regs = ",\n".join(
        '                new Reg { Name = "%s", Offset = 0x%X, Bytes = %d, Reset = 0x%X, ReadMask = 0x%X, WriteMask = 0x%X, W1cMask = 0x%X }'
        % ((r["name"], r["offset"], r["width_bits"] // BITS_PER_BYTE, r["reset"]) + r["masks"]) for r in t["registers"])
    byname = {r["name"]: r for r in t["registers"]}
    props, hookinit = [], []
    for h in t.get("hooks", []):
        r, p = byname[h["register"]], ident(h["property"])
        wmask = (1 << r["width_bits"]) - 1
        props.append("        // %s raw = round(%s * %s) << %d\n        public double %s { get; set; } = %r;\n"
                     % (r["name"], p, h["counts_per_unit"], num(h["shift"]), p, float(h["default"])))
        hookinit.append('            Find(0x%X).Source = () => (ulong)(((long)Math.Round(%s * %r)) << %d) & 0x%XUL;\n'
                        % (r["offset"], p, float(h["counts_per_unit"]), num(h["shift"]), wmask))
    return CS % {
        "header": _header(t, "//"), "cls": cls, "ns": NAMESPACE[bus],
        "iface": "II2CPeripheral" if bus == "i2c" else "ISPIPeripheral",
        "big": str(t["byte_order"] == "big").lower(), "autoinc": str(bool(t["auto_increment"])).lower(),
        "rbit": t["spi_read_bit"], "amask": t["spi_addr_mask"], "unm": t["unmapped_read"] & BYTE_MASK, "bpb": BITS_PER_BYTE,
        "regs": regs, "props": "".join(props), "hookinit": "".join(hookinit),
        "busapi": I2C_API if bus == "i2c" else SPI_API,
    }


def write_code(t, outdir):
    """Write the model of loaded table t into outdir; return its path."""
    os.makedirs(outdir, exist_ok=True)
    if t["bus"] == "mmio":
        path, code = os.path.join(outdir, ident(t["part"]).lower() + "_stub.py"), gen_mmio(t)
    else:
        path, code = os.path.join(outdir, class_name(t) + ".cs"), gen_cs(t, class_name(t))
    with open(path, "w", encoding="utf-8") as f:
        f.write(code)
    return path


def generate(table_path, outdir, at=None):
    """Write stub + repl snippet; return dict of paths. at = mmio base address, or i2c/spi controller name."""
    t = load(table_path)
    outdir = os.path.abspath(outdir)
    inst = ident(t["part"]).lower()
    code = write_code(t, outdir)
    if t["bus"] == "mmio":
        addr = num(at) if at is not None else 0
        size = num(t["mmio_size"])
        repl = ('%s: Python.PythonPeripheral @ sysbus <0x%X, +0x%X>\n    size: 0x%X\n    initable: true\n    filename: "%s"\n'
                % (inst, addr, size, size, code.replace("\\", "/")))
        include = None
    else:
        # i2c: 7-bit address; spi: chip-select number, or none for controllers with a null registration point (STM32 SPI)
        bus_addr = "0x%X" % num(t["i2c_address"]) if t["bus"] == "i2c" else str(t.get("spi_cs", ""))
        repl = ("%s: %s @ %s %s" % (inst, repl_type(t), at or DEFAULT_PARENT[t["bus"]], bus_addr)).rstrip() + "\n"
        include = code
    rp = os.path.join(outdir, inst + ".repl")
    with open(rp, "w", encoding="utf-8") as f:
        f.write(repl)
    return {"code": code, "repl": rp, "include": include, "instance": inst, "datasheet": t["datasheet"]}


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    print(json.dumps(generate(argv[0], argv[1], *argv[2:3]), indent=1))
