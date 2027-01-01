"""Register table -> Renode peripheral model (standard library only, so it also runs as a script).

A register table is JSON written from a part's datasheet:
  part, bus (mmio|i2c|spi), mmio_size | i2c_address,
  registers: [{name, offset, width_bits, reset, access, fields?:[{name,lsb,width,access}],
              page?: the datasheet page (1-based, as the PDF counts) the register was read from}]
    name: letters, digits and _ (it is written into the generated code); offset: from 0, one byte on
    I2C, within spi_addr_mask on SPI, inside mmio_size on MMIO; width_bits: 8..64 in whole bytes.
    access (a register's, or a field's for its bits; ACCESS): r, w, rw; w1c / w1s / w1t (writing 1
    clears / sets / toggles a bit), w0c / w0s / w0t (writing 0 does), wclr / wset (any write clears /
    sets the bits); rclr / rset (reading clears / sets them). All but w are readable.
  optional: datasheet (http(s) URL of the part's datasheet, on the manufacturer's own site: copied into
            the generated code's header and, on a board export, into the part's `attached` entry),
            note (free text: where a value came from if not the datasheet's tables),
            no_pages (why the registers cite no datasheet page, when they cannot: say a PDF that could
            not be downloaded),
            parts (the part numbers the table models, default [part]: ["LM75", "LM75B", "LM75C"]),
            order_codes (ordering-code prefixes of those parts: ["LM75BIM", "LM75CIM"]; a board part
            whose number goes on past a part number matches only through these when they are given),
            straps (i2c: [{pin, add: {GND|VCC|SDA|SCL: n}, aliases?: [pin names]}], what each address pin
            adds to i2c_address for the level it is tied to, as data/renode_classes.json writes them),
            byte_order (big|little), auto_increment (bool), spi_read_bit, spi_addr_mask, spi_cs,
            unmapped_read, hooks: [{kind: value_source, register, property (a C# property name: A-Z first,
            then letters, digits, _; not a name the generated class uses, RESERVED, nor its class name),
            counts_per_unit, shift, default, constant: bits below shift that always read 1 beside the value},
            {kind: formula, register, value: an expression (below)}],
            properties ({name: its value at the start}: what a user sets on the part, for the formulas),
            terms ({name: expression}: what several formulas have in common),
            spi_increment_bit (the command byte's bit that has the part step on from register to register; where a table names one,
            a transfer without it stays on its register),
            lacks ({the part's pins, as a pattern, or "": a sentence}: what the model leaves out that a user of it would miss; told with
            every run on a board where one of these pins goes somewhere, "" on any),
            reset_bits (on a register: a mask; writing 1 to one of these puts every register back to its reset
            value, so the bit itself reads as its reset value again)
    A formula gives what a register reads from the others and from properties that a user sets: CURRENT = SHUNT_VOLTAGE * CALIBRATION / 4096.
    In it: whole numbers, the names of registers (their value as it stands, unsigned), of terms and of properties (numbers with a
    fraction), + - * / // % << >> & | ^ ~, comparisons, and, or, not, `a if c else b`, and the functions round(x), s(x, bits) (the low
    bits as two's complement), clamp(x, low, high), abs(x). Its value is cut to a whole number, and that to the register's width.
    fields: lsb and width inside the register (lsb + width <= width_bits), no two overlapping.
Output: <part>_stub.py (mmio, Python.PythonPeripheral) or <Part>Stub.cs (i2c/spi, compiled by Renode at
        load with `include @<Part>Stub.cs`), plus a <part>.repl snippet.
Used by renode_parts / export_renode for board parts with no Renode class (tables in
data/register_tables/), and by modelgen/gen/stub.py, the command-line wrapper:
  python -I modelgen/gen/stub.py table.json outdir [mmio_base | i2c/spi parent]
Verified in Renode by modelgen/run/stub/verify.py.
"""
import ast
import json
import math
import os
import re
import sys
from urllib.parse import urlsplit

# access kind -> what a read or a write does to its bits, one mask per action (MASKS). The kinds past
# r / w / rw / w1c are SystemRDL's onread / onwrite properties as PeakRDL-renode (Antmicro, Apache-2.0)
# maps them to Renode FieldModes: rclr, rset, woset, woclr, wot, wzs, wzc, wzt, wclr, wset; the idea is
# theirs, this code is not.
ACCESS = {"r": ("read",), "w": ("write",), "rw": ("read", "write"),
          "w1c": ("read", "w1c"), "w1s": ("read", "w1s"), "w1t": ("read", "w1t"),
          "w0c": ("read", "w0c"), "w0s": ("read", "w0s"), "w0t": ("read", "w0t"),
          "wclr": ("read", "wclr"), "wset": ("read", "wset"), "rclr": ("read", "rclr"), "rset": ("read", "rset")}
MASKS = ("read", "write", "w1c", "w1s", "w1t", "w0c", "w0s", "w0t", "wclr", "wset", "rclr", "rset")
WRITE_MASKS = MASKS[1:10]                       # a register with none of these ignores writes
BUSES = ("mmio", "i2c", "spi")
BITS_PER_BYTE = 8
BYTE_MASK = (1 << BITS_PER_BYTE) - 1
MAX_WIDTH = 64                                  # the C# model keeps a register in a ulong
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")    # a register name, written into a C# string and Python
PROPERTY = re.compile(r"[A-Z][A-Za-z0-9_]*")    # a hook's C# property: capitalised, so never a keyword
                                                # or one of the generated class's own (lower-case) fields
DEFAULTS = {
    "byte_order": "big",          # multi-byte register order on serial buses
    "auto_increment": True,        # serial pointer moves to next register after a full register
    "spi_read_bit": 0x80,          # command byte bit that marks a read
    "spi_addr_mask": 0x7F,         # command byte bits holding the register address
    "unmapped_read": 0,            # value returned for unknown offsets
    "mmio_size": 0x100,
}
DEFAULT_PARENT = {"i2c": "i2c1", "spi": "spi1"}  # controller name in most shipped platforms
FORMULA_CALLS = {"round": 1, "s": 2, "clamp": 3, "abs": 1}
HOOK_DEFAULTS = {"counts_per_unit": 1.0, "shift": 0, "default": 0.0, "constant": 0}
STRAP_LEVELS = ("GND", "VCC", "SDA", "SCL")
MAX_I2C_ADDR = 0x7F                             # 7-bit addressing
DATASHEET_URL = re.compile(r"https?://\S+")   # one token: it is written into a code comment
CLASS_SUFFIX = "Stub"
NAMESPACE = {"i2c": "I2C", "spi": "SPI"}         # Renode peripheral namespace per serial bus


def num(v):
    return int(v, 0) if isinstance(v, str) else int(v)


def masks(reg):
    """{action: mask} (MASKS, the non-zero ones) from register- or field-level access."""
    full = (1 << reg["width_bits"]) - 1
    parts = [(f.get("access"), ((1 << f["width"]) - 1) << f["lsb"]) for f in reg.get("fields") or []]
    if not parts:
        parts = [(reg.get("access"), full)]
    out = {}
    for acc, m in parts:
        if acc not in ACCESS:
            raise ValueError("%s: bad access %r (one of %s)" % (reg["name"], acc, ", ".join(ACCESS)))
        for action in ACCESS[acc]:
            out[action] = out.get(action, 0) | m
    return {a: out[a] & full for a in MASKS if out.get(a, 0) & full}


def _int(v, what, lo, hi=None):
    """v as an int (0x.. strings too) within lo..hi, else ValueError naming what."""
    try:
        n = num(v) if not isinstance(v, (bool, float)) else None
    except (TypeError, ValueError):
        n = None
    if n is None or n < lo or (hi is not None and n > hi):
        raise ValueError("%s must be a whole number from %s%s, got %r" % (what, lo, "" if hi is None else " to 0x%X" % hi, v))
    return n


def _finite(v, what):
    """v if it is a number a C# double holds (not nan, inf, or an int past float's range), else ValueError."""
    try:
        ok = not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
    except OverflowError:           # an int too large for a float
        ok = False
    if not ok:
        raise ValueError("%s must be a finite number, got %r" % (what, v))
    return v


def _objects(v, what):
    """v if it is a list of JSON objects, else ValueError naming what."""
    if not isinstance(v, list) or not all(isinstance(x, dict) for x in v):
        raise ValueError("%s must be a list of objects, got %r" % (what, v))
    return v


def _check_straps(t):
    straps = t.get("straps") or []
    if not isinstance(straps, list):
        raise ValueError("straps must be a list")
    for st in straps:
        ok = (isinstance(st, dict) and isinstance(st.get("pin"), str) and isinstance(st.get("add"), dict)
              and st["add"] and all(lv in STRAP_LEVELS and isinstance(v, int) for lv, v in st["add"].items())
              and isinstance(st.get("aliases", []), list) and all(isinstance(a, str) for a in st.get("aliases", [])))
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
    if not isinstance(t.get("part"), str) or not t["part"].isprintable() or not ident(t["part"])[:1].isalpha():
        raise ValueError("part must be a name on one line starting with a letter (it names the generated class)")
    if t["bus"] not in BUSES:
        raise ValueError("bus must be one of %s" % (BUSES,))
    for key, default in (("parts", [t["part"]]), ("order_codes", [])):
        v = t.setdefault(key, default)
        if not (isinstance(v, list) and (v or key == "order_codes")
                and all(isinstance(x, str) and x.strip() and x.isprintable() for x in v)):
            raise ValueError("%s must be a list of part numbers, got %r" % (key, v))
    url = t.get("datasheet")
    if url not in (None, "") and not _is_url(url):
        raise ValueError("datasheet must be an http(s) URL, got %r" % (url,))
    t["datasheet"] = url or ""
    if "no_pages" in t and not (isinstance(t["no_pages"], str) and t["no_pages"].strip()):
        raise ValueError("no_pages must say why the registers cite no page, got %r" % (t["no_pages"],))
    if "i2c_address" in t:
        t["i2c_address"] = _int(t["i2c_address"], "i2c_address (a 7-bit address)", 0, MAX_I2C_ADDR)
    if t.get("straps") and t["bus"] != "i2c":
        raise ValueError("straps are for i2c tables")
    _check_straps(t)
    _check_bus(t)
    seen, names = set(), set()
    for r in _objects(t.get("registers"), "registers"):
        if not isinstance(r.get("name"), str) or not NAME.fullmatch(r["name"]) or r["name"] in names:
            raise ValueError("register name %r: want a new name of letters, digits and _ (not first a digit)" % (r.get("name"),))
        names.add(r["name"])
        r["width_bits"] = _int(r.get("width_bits"), r["name"] + ": width_bits", BITS_PER_BYTE, MAX_WIDTH)
        if r["width_bits"] % BITS_PER_BYTE:
            raise ValueError("%s: width must be whole bytes" % r["name"])
        r["offset"] = _int(r.get("offset"), r["name"] + ": offset", 0, _max_offset(t, r))
        if t["bus"] == "spi" and r["offset"] & ~t["spi_addr_mask"]:
            raise ValueError("%s: offset 0x%X has bits outside spi_addr_mask 0x%X" % (r["name"], r["offset"], t["spi_addr_mask"]))
        r["reset"] = _int(r.get("reset", 0), r["name"] + ": reset", 0, (1 << r["width_bits"]) - 1)
        if r["offset"] in seen:
            raise ValueError("duplicate offset 0x%x" % r["offset"])
        seen.add(r["offset"])
        page = r.get("page")
        if page is not None and not (type(page) is int and page >= 1):
            raise ValueError("%s: page must be a page number from 1, got %r" % (r["name"], page))
        _check_fields(r)
        r["masks"] = masks(r)
        r["reset_bits"] = _int(r.get("reset_bits", 0), r["name"] + ": reset_bits", 0, (1 << r["width_bits"]) - 1)
    t["registers"].sort(key=lambda r: r["offset"])
    regs = {r["name"]: r for r in t["registers"]}
    props = _check_properties(t, regs)
    for h in _objects(t.setdefault("hooks", []), "hooks"):
        if h.get("kind") == "formula":
            if h.get("register") not in regs:
                raise ValueError("bad hook %r: a formula is for a register of the table" % h)
            h["code"], h["reads"] = formula_cs(h.get("value"), regs, t["properties"], h["register"], t["terms"])
            continue
        for k, v in HOOK_DEFAULTS.items():
            h.setdefault(k, v)
        if h.get("kind") != "value_source" or h.get("register") not in regs:
            raise ValueError("bad hook %r: want kind value_source or formula on a register of the table" % h)
        p = h.get("property")
        _check_property(p, t, props)
        props.add(p)
        _finite(h["counts_per_unit"], p + ": counts_per_unit")
        _finite(h["default"], p + ": default")
        h["shift"] = _int(h["shift"], p + ": shift", 0, regs[h["register"]]["width_bits"] - 1)
        h["constant"] = _int(h["constant"], p + ": constant (bits below shift)", 0, (1 << h["shift"]) - 1)
    if len({h["register"] for h in t["hooks"]}) < len(t["hooks"]):
        raise ValueError("two hooks for one register")
    _no_circles(t)
    lacks = t.get("lacks", {})
    if not isinstance(lacks, dict) or not all(isinstance(x, str) for x in lacks.values()):
        raise ValueError("lacks must be {pins: what isn't simulated}")
    return t


def _check_property(p, t, taken):
    if not isinstance(p, str) or not PROPERTY.fullmatch(p) or p in RESERVED or p == class_name(t) or p in taken:
        raise ValueError("hook property %r: want a new C# property name (A-Z first, then letters, digits, _), not "
                         "another hook's, the class name %s or a name the generated class already uses "
                         "(renode_stub.RESERVED)" % (p, class_name(t)))


def _check_properties(t, regs):
    """The table's properties and terms, checked; the properties' names."""
    for key in ("properties", "terms"):
        if not isinstance(t.setdefault(key, {}), dict):
            raise ValueError("%s must be an object" % key)
    known = set()
    for p, v in t["properties"].items():
        _check_property(p, t, known | set(regs))
        _finite(v, p)
        known.add(p)
    for name in t["terms"]:
        if not NAME.fullmatch(name) or name in regs or name in known:
            raise ValueError("term %r: want a name of its own of letters, digits and _" % name)
    return known


def formula_cs(text, regs, properties, what, terms=None):
    """(C# for a formula's value as a long, the registers it reads)."""
    terms = terms or {}
    bad = lambda why: ValueError("%s: formula %r: %s" % (what, text, why))
    reads, open_terms = set(), []

    def parsed(x):
        try:
            return ast.parse(x.strip(), mode="eval").body
        except (SyntaxError, ValueError, AttributeError):
            raise bad("%r is not an expression" % (x,)) from None
    plain = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*"}
    whole = {ast.LShift: "<<", ast.RShift: ">>", ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^", ast.FloorDiv: "/", ast.Mod: "%"}
    compare = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!="}

    def go(n):                          # -> (C#, "long" | "double" | "bool")
        if isinstance(n, ast.Constant) and type(n.value) is int and abs(n.value) < 1 << 62:
            return "%dL" % n.value, "long"
        if isinstance(n, ast.Constant) and type(n.value) is float and math.isfinite(n.value):
            return repr(n.value), "double"
        if isinstance(n, ast.Name) and n.id in regs:
            reads.add(n.id)
            return "(long)Current(Find(0x%X))" % regs[n.id]["offset"], "long"
        if isinstance(n, ast.Name) and n.id in properties:
            return n.id, "double"
        if isinstance(n, ast.Name) and n.id in terms:
            if n.id in open_terms:
                raise bad("the term %s comes back to itself" % n.id)
            open_terms.append(n.id)
            got = go(parsed(terms[n.id]))
            open_terms.pop()
            return got
        if isinstance(n, ast.Name):
            raise bad("%s is no register, property or term of the table" % n.id)
        if isinstance(n, ast.BinOp):
            (a, x), (b, y) = number(n.left), number(n.right)
            if type(n.op) in plain:
                return "(%s %s %s)" % (a, plain[type(n.op)], b), "double" if "double" in (x, y) else "long"
            if isinstance(n.op, ast.Div):
                return "((double)%s / %s)" % (a, b), "double"
            if type(n.op) in whole:
                if "double" in (x, y):
                    raise bad("%s takes whole numbers: round() the others" % ast.unparse(n))
                shift = type(n.op) in (ast.LShift, ast.RShift)
                return "(%s %s %s)" % (a, whole[type(n.op)], "(int)(%s)" % b if shift else b), "long"
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            return "(!%s)" % truth(n.operand), "bool"
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.Invert)):
            a, x = number(n.operand)
            if isinstance(n.op, ast.Invert) and x == "double":
                raise bad("~ takes a whole number")
            return "(%s%s)" % ("-" if isinstance(n.op, ast.USub) else "~", a), x
        if isinstance(n, ast.BoolOp):
            return "(%s)" % ((" && " if isinstance(n.op, ast.And) else " || ").join(map(truth, n.values))), "bool"
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in compare:
            return "(%s %s %s)" % (number(n.left)[0], compare[type(n.ops[0])], number(n.comparators[0])[0]), "bool"
        if isinstance(n, ast.IfExp):
            (a, x), (b, y) = number(n.body), number(n.orelse)
            kind = "double" if "double" in (x, y) else "long"
            return "(%s ? (%s)%s : (%s)%s)" % (truth(n.test), kind, a, kind, b), kind
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords and FORMULA_CALLS.get(n.func.id) == len(n.args):
            f, args = n.func.id, [number(a) for a in n.args]
            if f == "round":
                return "(long)Math.Round((double)%s, MidpointRounding.AwayFromZero)" % args[0][0], "long"
            if f == "abs":
                return "Math.Abs(%s)" % args[0][0], args[0][1]
            if f == "s":
                if "double" in (args[0][1], args[1][1]):
                    raise bad("s() takes whole numbers")
                return "((%s << (int)(64L - %s)) >> (int)(64L - %s))" % (args[0][0], args[1][0], args[1][0]), "long"
            kind = "double" if "double" in [k for _, k in args] else "long"
            return "Math.Max((%s)%s, Math.Min((%s)%s, (%s)%s))" % (kind, args[1][0], kind, args[2][0], kind, args[0][0]), kind
        raise bad("%s can't stand in one" % ast.unparse(n))

    def number(n):
        code, kind = go(n)
        return ("(%s ? 1L : 0L)" % code, "long") if kind == "bool" else (code, kind)

    def truth(n):
        code, kind = go(n)
        return code if kind == "bool" else "(%s != 0)" % code
    return "(long)(%s)" % number(parsed(text))[0], reads


def _no_circles(t):
    """Formulas read registers that may have formulas of their own, but never come back to where they started."""
    of = {h["register"]: h["reads"] for h in t["hooks"] if h["kind"] == "formula"}

    def follow(name, seen):
        if name in seen:
            raise ValueError("formulas go round in a circle: %s" % " -> ".join([*seen, name]))
        for n in sorted(of.get(name, ())):
            follow(n, [*seen, name])
    for name in of:
        follow(name, [])


def _check_bus(t):
    """The bus settings a model is built from: byte values on a serial bus, a read bit outside the
    address bits, an MMIO block size."""
    if t["byte_order"] not in ("big", "little") or not isinstance(t["auto_increment"], bool):
        raise ValueError("byte_order must be big or little and auto_increment true or false")
    if t["bus"] == "spi":
        rbit = _int(t["spi_read_bit"], "spi_read_bit", 1, BYTE_MASK)
        amask = _int(t["spi_addr_mask"], "spi_addr_mask", 1, BYTE_MASK)
        if rbit & amask:
            raise ValueError("spi_read_bit 0x%X overlaps spi_addr_mask 0x%X" % (rbit, amask))
        t["spi_read_bit"], t["spi_addr_mask"] = rbit, amask
        t["spi_increment_bit"] = _int(t.get("spi_increment_bit", 0), "spi_increment_bit", 0, BYTE_MASK)
        if t["spi_increment_bit"] & (rbit | amask):
            raise ValueError("spi_increment_bit 0x%X overlaps the read bit or the address" % t["spi_increment_bit"])
        if "spi_cs" in t:
            t["spi_cs"] = _int(t["spi_cs"], "spi_cs", 0)
    t["mmio_size"] = _int(t["mmio_size"], "mmio_size", 1)
    t["unmapped_read"] = _int(t["unmapped_read"], "unmapped_read", 0, None if t["bus"] == "mmio" else BYTE_MASK)


def _max_offset(t, r):
    """The highest offset a register can have and still be reached on the table's bus."""
    if t["bus"] == "spi":
        return t["spi_addr_mask"]
    if t["bus"] == "mmio":
        return t["mmio_size"] - r["width_bits"] // BITS_PER_BYTE
    return BYTE_MASK                    # I2C: the pointer is the first byte written


def _check_fields(r):
    """Fields inside their register (a field past it would be cut silently), none overlapping."""
    used = 0
    if "fields" in r:
        _objects(r["fields"], r["name"] + ": fields")
    for f in r.get("fields") or []:
        what = "%s.%s" % (r["name"], f.get("name"))
        lsb = _int(f.get("lsb"), what + ": lsb", 0, r["width_bits"] - 1)
        width = _int(f.get("width"), what + ": width", 1, r["width_bits"])
        if lsb + width > r["width_bits"]:
            raise ValueError("%s: bits %d..%d run past its %d-bit register" % (what, lsb, lsb + width - 1, r["width_bits"]))
        span = ((1 << width) - 1) << lsb
        if span & used:
            raise ValueError("%s overlaps another field" % what)
        used |= span


def ident(s):
    return "".join(c if c.isascii() and c.isalnum() else "_" for c in s)


def class_name(t):
    """The generated C# class of an i2c/spi table: LM75B -> LM75BStub."""
    return ident(t["part"]) + CLASS_SUFFIX


def repl_type(t):
    """The type a .repl names the generated i2c/spi peripheral by: I2C.LM75BStub."""
    return "%s.%s" % (NAMESPACE[t["bus"]], class_name(t))


def _header(t, comment):
    lines = ["Generated from the register table of %s by kicad_mcp/datasheets/renode_stub.py -- do not edit" % t["part"]]
    if t["datasheet"]:
        lines.append("Datasheet: " + t["datasheet"])
    return "".join("%s %s\n" % (comment, ln) for ln in lines)


# ---------------------------------------------------------------- mmio (Python)
def _py_masks(m):
    return "{%s}" % ", ".join("'%s': 0x%X" % kv for kv in m.items())


def gen_mmio(t):
    if t.get("hooks"):
        print("warning: hooks are not supported for mmio stubs (Python peripheral has no properties)", file=sys.stderr)
    rows = "\n".join("    0x%X: (%r, %d, 0x%X, %s)," % (r["offset"], r["name"], r["width_bits"], r["reset"],
                                                       _py_masks({**r["masks"], **({"reset": r["reset_bits"]} if r["reset_bits"] else {})}))
                     for r in t["registers"])
    return '''%(header)s# offset: (name, width_bits, reset, {action: mask}); actions as kicad_mcp/datasheets/renode_stub.py's MASKS
REGS = {
%(rows)s
}
UNMAPPED_READ = 0x%(unm)X
if request.IsInit:
    state = dict((o, REGS[o][2]) for o in REGS)
elif request.IsRead:
    o = request.Offset
    if o in REGS:
        m = REGS[o][3]
        request.Value = state[o] & m.get('read', 0)
        state[o] = (state[o] & ~m.get('rclr', 0)) | m.get('rset', 0)
    else:
        request.Value = UNMAPPED_READ
elif request.IsWrite:
    o = request.Offset
    if o in REGS:
        name, width, reset, m = REGS[o]
        v, x = request.Value, state[o]
        nv = ~v & ((1 << width) - 1)
        g = lambda k: m.get(k, 0)
        x = (x & ~g('write')) | (v & g('write'))
        x = (x & ~(v & g('w1c')) & ~(nv & g('w0c'))) | (v & g('w1s')) | (nv & g('w0s'))
        x ^= (v & g('w1t')) | (nv & g('w0t'))
        state[o] = (x & ~g('wclr')) | g('wset')
        if v & g('reset'):
            state = dict((k, REGS[k][2]) for k in REGS)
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
        private const byte SpiIncrementBit = 0x%(inc)X;
        private const byte UnmappedRead = 0x%(unm)X;
        private const int BitsPerByte = %(bpb)d;

        private class Reg
        {
            public string Name; public long Offset; public int Bytes; public ulong Reset, Value;
            public ulong %(maskfields)s;
            public ulong ResetBits;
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
            byteIndex = 0; pending = 0; addressed = false; writing = false; command = false; wasRead = false;
        }

        private Reg Find(long offset) { return regs.FirstOrDefault(r => r.Offset == offset); }
        private ulong Current(Reg r) { return r.Source != null ? r.Source() : r.Value; }
        private int Shift(Reg r, int idx) { return BitsPerByte * (BigEndian ? r.Bytes - 1 - idx : idx); }

        private void Advance()
        {
            byteIndex = 0; pending = 0;
            if(!AutoIncrement || stay) { return; }
            var next = regs.FirstOrDefault(r => r.Offset > pointer);
            pointer = (next ?? regs[0]).Offset;
        }

        private byte ReadByte()
        {
            var r = Find(pointer);
            if(r == null) { this.Log(LogLevel.Warning, "read of unmapped register 0x{0:X}", pointer); return UnmappedRead; }
            writing = false; wasRead = true;
            if(byteIndex == 0)
            {
                latched = Current(r) & r.ReadMask;
                r.Value = (r.Value & ~r.RclrMask) | r.RsetMask;
            }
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
            if((%(writemasks)s) == 0) { this.Log(LogLevel.Warning, "write to read-only {0} ignored", r.Name); }
            ulong v = pending, nv = ~pending, x = r.Value;
            x = (x & ~r.WriteMask) | (v & r.WriteMask);
            x = (x & ~(v & r.W1cMask) & ~(nv & r.W0cMask)) | (v & r.W1sMask) | (nv & r.W0sMask);
            x ^= (v & r.W1tMask) | (nv & r.W0tMask);
            r.Value = (x & ~r.WclrMask) | r.WsetMask;
            if((v & r.ResetBits) != 0) { foreach(var each in regs) { each.Value = each.Reset; } }
            Advance();
        }

        private readonly List<Reg> regs;
        private long pointer;
        private int byteIndex;
        private ulong pending, latched;
        private bool addressed, writing, command, spiRead, wasRead, stay;
    }
}
'''

I2C_API = r'''        // first written byte of a transaction selects the register; further bytes write it
        public void Write(byte[] data)
        {
            // written to after it was read from: between the two there was another START, and the register comes first again
            if(wasRead) { EndTransaction(); }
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
                stay = SpiIncrementBit != 0 && (data & SpiIncrementBit) == 0;
                return 0;
            }
            if(spiRead) { return ReadByte(); }
            WriteByte(data);
            return 0;
        }'''


# a value_source hook: a settable property, and the register's read taken from it
HOOK_PROP = "        // %s raw = round(%s * %s) << %d%s\n        public double %s { get; set; } = %r;\n"
FORMULA_PROP = "        public double %s { get; set; } = %r;\n"
FORMULA_INIT = "            Find(0x%X).Source = () => (ulong)%s & 0x%XUL;\n"
HOOK_INIT = "            Find(0x%X).Source = () => (ulong)(((long)Math.Round(%s * %r)) << %d) & 0x%XUL%s;\n"
IFACE = {"i2c": "II2CPeripheral", "spi": "ISPIPeripheral"}  # the Renode interface per serial bus


def _cs_mask(action):
    """The C# Reg field of an action's mask: w1c -> W1cMask."""
    return action.capitalize() + "Mask"


def _identifiers(code):
    """The identifiers C# code names, leaving out comments, string literals and %-placeholders."""
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", re.sub(r'//[^\n]*|"(?:\\.|[^"\\])*"|%(?:\(\w+\))?[sdrX]', " ", code)))


# Every name the generated C# uses, from the templates themselves and what they are filled with: a hook
# property named like one does not compile (CS0102 a second BigEndian, CS0176 Math.Round on a property
# named Math), so load refuses it. Computed, so a name added to a template is reserved with it.
RESERVED = frozenset(_identifiers("\n".join([CS, I2C_API, SPI_API, HOOK_PROP, HOOK_INIT, FORMULA_PROP, FORMULA_INIT, "MidpointRounding AwayFromZero Abs Max Min"] + list(IFACE.values())
                                            + list(NAMESPACE.values()) + [_cs_mask(a) for a in MASKS])))


def gen_cs(t, cls):
    bus = t["bus"]
    regs = ",\n".join(
        '                new Reg { Name = "%s", Offset = 0x%X, Bytes = %d, Reset = 0x%X%s }'
        % (r["name"], r["offset"], r["width_bits"] // BITS_PER_BYTE, r["reset"],
           "".join(", %s = 0x%X" % (_cs_mask(a), m) for a, m in r["masks"].items())
           + (", ResetBits = 0x%X" % r["reset_bits"] if r["reset_bits"] else "")) for r in t["registers"])
    byname = {r["name"]: r for r in t["registers"]}
    props, hookinit = [], []
    for p, v in t["properties"].items():
        props.append(FORMULA_PROP % (p, float(v)))
    for h in t["hooks"]:
        if h["kind"] == "formula":
            r = byname[h["register"]]
            hookinit.append(FORMULA_INIT % (r["offset"], h["code"], (1 << r["width_bits"]) - 1))
            continue
        r, p = byname[h["register"]], ident(h["property"])
        wmask = (1 << r["width_bits"]) - 1
        always = " | 0x%XUL" % h["constant"] if h["constant"] else ""
        props.append(HOOK_PROP % (r["name"], p, h["counts_per_unit"], h["shift"], always, p, float(h["default"])))
        hookinit.append(HOOK_INIT % (r["offset"], p, float(h["counts_per_unit"]), h["shift"], wmask, always))
    return CS % {
        "header": _header(t, "//"), "cls": cls, "ns": NAMESPACE[bus],
        "iface": IFACE[bus],
        "big": str(t["byte_order"] == "big").lower(), "autoinc": str(bool(t["auto_increment"])).lower(),
        "rbit": t["spi_read_bit"], "amask": t["spi_addr_mask"], "inc": t.get("spi_increment_bit", 0), "unm": t["unmapped_read"] & BYTE_MASK, "bpb": BITS_PER_BYTE,
        "regs": regs, "props": "".join(props), "hookinit": "".join(hookinit),
        "busapi": I2C_API if bus == "i2c" else SPI_API, "maskfields": ", ".join(_cs_mask(a) for a in MASKS),
        "writemasks": " | ".join("r." + _cs_mask(a) for a in WRITE_MASKS),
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
