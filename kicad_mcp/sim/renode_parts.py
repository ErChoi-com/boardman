"""External parts of a board that Renode can simulate, attached to the MCU's buses as .repl entries.

renode_parts(schematic, mcu) looks at every part but the MCU and:
1. matches its names (value, library symbol, MPN-like fields) to a Renode peripheral class by
   part number: a class's token is the part number in its name (Sensors.TI_LM74 -> LM74,
   SPI.Micron_MT25Q -> MT25Q, Sensors.SI70xx -> SI70xx, lower-case x any character); a part
   matches when its name starts with the token and goes on with nothing, a separator, or an
   ordering code (>= MIN_ORDER_SUFFIX characters from a letter: LIS2DW12TR, TMP108AIYFFR). A digit
   after the token is another part (LM74 vs LM741), and so is one variant letter (LM75 vs LM75B),
   also with its packing (LIS3DH vs LIS3DHHTR):
   no match rather than a wrong one; nor does a shorter token win through an ordering code when a
   longer one starts the name (LM75BD is not LM75 + BD when LM75B is known). Names that match
   different classes are refused;
2. finds the bus from the netlist: the part's pins reach MCU pins (directly or through a series
   resistor) whose functions -- the symbol's alternate pin functions, the pin name, or the
   firmware's pin map -- give both lines of one controller (I2Cn SCL+SDA, SPIn SCK+MOSI/MISO).
   A part on a bus its Renode class does not speak, or on a controller the CPU's Renode model
   lacks, is refused;
3. I2C: address = the part's I2C_ADDR field, else the class's datasheet base address plus what
   its strap pins add for the level they are tied to (GND / VCC / SDA / SCL, directly or by a
   resistor to a rail); a strap pin left on a signal net, or two parts on one address, is refused.
   A strap pin is found by its datasheet name or an alias (TMP108 A0 / ADD0); where the part number
   sets the address (TMP103A..H, SHT45-A/B/C, LM95245CIMM-1) the class's variants add the offset
   and a part number naming no known variant is refused. A level table that is not one sum per pin
   (ADXL345 ALT ADDRESS: 0x53 / 0x1D) is written as base 0 plus each level's full address.
   SPI: every device sits behind a SPI.SPIMultiplexer on its controller, selected by the MCU GPIO
   its chip-select pin is wired to (active low); a lone device with CS tied to ground is attached
   to the controller directly;
4. wires the class's interrupt outputs (IRQ, Interrupt1, ...) to the MCU GPIO the matching pin
   reaches (same name, or the part's one interrupt pin for the class's one interrupt output).
A part with no Renode class but a register table (renode_stub's format) is matched to the table's
part numbers (`parts`, else `part`) by the same rule, or to its ordering-code prefixes (`order_codes`;
a table that lists them matches no other ordering code), and placed by steps 2-3 (address: I2C_ADDR
field, else the table's i2c_address plus its straps); export_renode generates its model from the
table. One part number in several makers' tables (TI's 9-bit LM75B, NXP's 11-bit one) is settled by
the maker the part's Datasheet link or Manufacturer field names, each table's maker being its own
datasheet link's site; a part that names none of them is refused, saying so. Tables: the shipped
ones in data/register_tables/, then <project>/register_tables/*.json, then the caller's; a later
table for the same part replaces an earlier one.
A part that is one of the caller's own chips (silicon/: Verilog) comes before both; its other pins are joined to the
MCU's GPIOs as the schematic has them (silicon/renode.py), and it needs no bus.
Constructor params a class requires are filled when the board says how: underlyingMemory from a
Size field or the density in the part number (MX25R3235F -> 32 Mbit), an enum (SI70xx model) from
the member the part name starts with; otherwise the part is refused, naming the param.

Data: data/renode_classes.json (Renode 1.17.1's I2C/SPI slave classes, outputs, constructors,
enums; datasheet I2C base addresses and straps; each CPU file's I2C/SPI controller names).
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path

from ..datasheets import register_check as RC
from ..datasheets import renode_stub as RS
from ..sch.netlist import pin_alternates

DATA = Path(__file__).parents[1] / "data" / "renode_classes.json"
DISPLAYS = DATA.with_name("displays.json")    # boardman's own models of displays, in data/renode/
TABLES_DIR = Path(__file__).parents[1] / "data" / "register_tables"
PROJECT_TABLES = "register_tables"   # folder next to the project's root schematic for the user's own tables
REGISTER_TABLE = "register_table"    # `model` of an attached part whose Renode model is generated from a table
OWN_CHIP = "own_chip"                # `model` of one that is a chip of the user's own (silicon/)
SERIAL_BUSES = ("i2c", "spi")        # tables for board parts; an MMIO table is a block inside a chip
MIN_TOKEN_LEN = 4                 # a class token shorter than this is too generic to match on
MIN_ORDER_SUFFIX = 2              # chars after a part number read as an ordering code, not a variant letter
MAX_I2C_ADDR = 0x7F               # 7-bit addressing
BITS_PER_BYTE = 8
# capacities in part numbers that aren't their digits in Mbit (a power of two, maybe with a 0 or a 5 behind it)
DENSITY_CODES = {"MX25R": {"512": 0.5}, "GD25LQ": {"255": 256, "05": 0.5, "256": 256}, "P25Q": {"05": 0.5}}
UNIT_SCALE = {"": 1, "K": 1 << 10, "M": 1 << 20, "G": 1 << 30}
MPN_KEYS = ("MPN", "PARTNUMBER", "MFRPN", "MFGPN")          # normalised field-name fragments
ADDR_KEYS = ("I2CADDR", "I2CADDRESS", "ADDR", "ADDRESS")     # normalised field names
MAKER_KEYS = ("MANUFACTURER", "MANUFACTURERNAME", "MFR", "MFRNAME", "MFG", "MAKER", "VENDOR")
DATASHEET_KEY = "DATASHEET"
SIZE_KEYS = ("SIZE", "CAPACITY", "DENSITY", "MEMORYSIZE")
CS_NAMES = ("CS", "CSN", "NCS", "CSB", "SS", "NSS", "SSN", "S")     # S: Micron's and ST's flash chips
ASYNC_NAMES = {"TX", "RX", "TXD", "RXD"}       # a transceiver's pins: on no I2C or SPI, whatever else the MCU's pins could do
INT_PIN_PREFIXES = ("INT", "IRQ", "ALERT")
INT_OUT_WORDS = ("IRQ", "INT", "ALERT", "READY")
NOT_ICS = ("R", "C", "L", "FB", "D", "TP", "Y", "X", "JP", "H", "MH", "FID")
I2C_LINES = ("SCL", "SDA")
WIRES_PORT, FREE_WIRES = "gpio0", 1000     # where a bus's wires stand on an MCU whose serial blocks go to any pin: on a port, above its pins' numbers
MEM_PARAM = "underlyingMemory"
MUX_CLASS = "SPI.SPIMultiplexer"
# a Renode class that answers for one member of the family where another is on the board: (class, part number, what differs)
DIFFERS = (("SPI.Micron_MT25Q", re.compile("MT25QL"), "Renode's model is the 1.8 V MT25QU: its ID reads 20 BB .., this 3 V part's 20 BA .."),)
# a Renode class that is wrong where boardman has its own: {class: (the one that takes its place, its file in data/renode)}
MENDED = {"I2C.BME280": ("I2C.BoardmanBme280", "BoardmanBme280.cs")}
VARIANTS = "variants"             # class key: [{re, add}], the part number (normalised) picks the address offset
PIN_ALIASES = "aliases"           # strap key: other names the datasheet / symbols give the strap pin


# ----------------------------------------------------------------------------- catalogue
@lru_cache(maxsize=1)
def catalogue() -> dict:
    out = json.loads(DATA.read_text(encoding="utf-8"))
    own = json.loads(DISPLAYS.read_text(encoding="utf-8"))["classes"]
    for name, c in own.items():
        out["classes"][name] = {**own.get(c.get("like"), {}), **c, "renode": c.get("like", name)}
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).replace("~{", "").replace("}", "").upper())


def class_token(cls: str) -> str | None:
    """The part number in a class name, x kept lower-case as a wildcard: TI_LM74 -> LM74."""
    segs = [s for s in cls.rpartition(".")[2].split("_") if s]
    idx = [i for i, s in enumerate(segs) if re.search(r"\d", s)]
    if not idx:
        return None
    i = idx[0]
    start = i - 1 if segs[i][0].isdigit() and i > 0 else i
    end = i
    while end + 1 < len(segs) and re.search(r"\d", segs[end + 1]):
        end += 1
    tok = "".join(segs[start:end + 1])
    tok = "".join(c if c == "x" else c.upper() for c in tok if c.isalnum())
    return tok if len(tok) >= MIN_TOKEN_LEN and tok[0].isalpha() else None


@lru_cache(maxsize=1)
def _tokens() -> dict:
    out: dict = {}
    for cls in catalogue()["classes"]:
        for t in catalogue()["classes"][cls].get("names") or filter(None, [class_token(cls)]):
            out.setdefault(t, []).append(cls)
    return out


def _split(name: str):
    """A name upper-cased without separators, and where separators stood."""
    s, seps = "", set()
    for ch in str(name).replace("~{", "").replace("}", "").upper():
        if ch.isalnum():
            s += ch
        else:
            seps.add(len(s))
    return s, seps


def _family(token: str) -> bool:
    """A token that names memories of every size, whose part numbers go on with the size: MX25R3235F."""
    return any(any(p == MEM_PARAM and need for p, need in ctor) for c in _tokens().get(token, ()) for ctor in catalogue()["classes"][c].get("ctors") or ())


def _lead(name: str, rules) -> list:
    """[(token, rule)] of the longest tokens (rules: (token, rule) pairs) the name starts with that also
    end where the name may: at its end or a separator ('exact'), there or before an ordering code
    ('part', see the module doc), or anywhere ('code': the token is an ordering-code prefix; 'family': a memory's). A
    shorter token never wins over a longer one the name starts with: LM75BD is not LM75 + ordering
    code BD when an LM75B is known."""
    s, seps = _split(name)
    ends = {}
    for tok, rule in rules:
        m = re.match("".join("[A-Z0-9]" if c == "x" else re.escape(c) for c in tok), s)
        if m:
            ends.setdefault(m.end(), []).append((tok, rule))
    if not ends:
        return []
    end = max(ends)
    rest = s[end:]
    # one letter and ST's "TR" (tape and reel) is a variant letter with its packing: LIS3DHHTR is a LIS3DHH, not a LIS3DH
    code = len(rest) >= MIN_ORDER_SUFFIX and rest[0].isalpha() and not re.fullmatch("[A-Z]TR", rest)
    ok = {"code": True, "exact": not rest or end in seps, "part": not rest or end in seps or code, "family": True}
    return sorted((tok, rule) for tok, rule in ends[end] if ok[rule])


def match_name(name: str) -> str | None:
    """The Renode class token this part name is (see the module doc), or None."""
    hit = _lead(name, [(t, "family" if _family(t) else "part") for t in _tokens()])
    return hit[0][0] if hit else None


def part_names(info: dict) -> list[str]:
    names = [str(info.get("value", "")), str(info.get("lib", "")).split(":")[-1]]
    for k, v in (info.get("fields") or {}).items():
        if any(x in _norm(k) for x in MPN_KEYS) and str(v).strip():
            names.append(str(v))
    return [n for n in names if n.strip()]


def match_part(info: dict):
    """(token, [classes], None) or (None, None, why-not) for a part's names."""
    hits: dict = {}
    for n in part_names(info):
        t = match_name(n)
        if t:
            hits.setdefault(t, []).append(n)
    if not hits:
        return None, None, None
    if len(hits) > 1:
        return None, None, "names match different Renode classes: " + "; ".join(
            f"{'/'.join(v)} -> {', '.join(_tokens()[t])}" for t, v in sorted(hits.items()))
    t = next(iter(hits))
    return t, sorted(_tokens()[t]), None


# ----------------------------------------------------------------------------- register tables
def table_token(part: str) -> str | None:
    """A register table's part number as a match token (as class_token: x is any character)."""
    tok = "".join(c if c == "x" else c.upper() for c in str(part) if c.isalnum())
    return tok if len(tok) >= MIN_TOKEN_LEN and tok[0].isalpha() else None


def table_rules(t: dict) -> dict:
    """token -> rule (_lead) of a loaded table: its part numbers (`parts`, else `part`), and its
    ordering-code prefixes (`order_codes`). A table that lists its ordering codes matches no other:
    LM75ADP is not an LM75 with ordering code ADP when the LM75's are LM75BIM / LM75CIM."""
    rule = "exact" if t["order_codes"] else "part"
    out = {table_token(p): rule for p in t["parts"]}
    out.update({table_token(c): "code" for c in t["order_codes"]})
    return out


def load_register_tables(schematic: str | None = None, extra=None) -> dict:
    """part -> {path, table, rules, maker} of the I2C/SPI register tables: the shipped ones, then
    <project>/register_tables/*.json next to schematic's root sheet, then extra (a .json file or a
    folder of them, or a list of either); a later table for the same part replaces an earlier one.
    maker: whose site the table's datasheet link is on (data/datasheet_hosts.json), which chooses
    between tables of one part number from different makers. A table that does not load raises
    ValueError naming its file."""
    from ..sch.hierarchy import project_root
    srcs = [(TABLES_DIR, False)]
    if schematic:
        srcs.append((Path(project_root(schematic)).parent / PROJECT_TABLES, False))
    if extra:
        srcs += [(Path(p), True) for p in ([extra] if isinstance(extra, (str, os.PathLike)) else extra)]
    out: dict = {}
    for src, given in srcs:
        if given and not src.exists():
            raise FileNotFoundError(f"no register table at {src}")
        for f in sorted(src.glob("*.json")) if src.is_dir() else [src] if src.is_file() else []:
            try:
                t = RS.load(str(f))
                if t["bus"] in SERIAL_BUSES and None in (rules := table_rules(t)):
                    raise ValueError(f"a part number or ordering code in {t['parts'] + t['order_codes']} is too short "
                                     f"to match ({MIN_TOKEN_LEN}+ letters and digits, a letter first)")
            except (ValueError, KeyError, TypeError) as e:          # JSONDecodeError is a ValueError
                raise ValueError(f"register table {f}: {e}") from None
            if t["bus"] in SERIAL_BUSES:
                maker = RC.datasheet_host(t["datasheet"])["manufacturer"] if t["datasheet"] else None
                out[RS.ident(t["part"])] = {"path": str(f.resolve()), "table": t, "rules": rules, "maker": maker}
    return out


def part_makers(info: dict) -> set:
    """The makers a part's fields name: its Datasheet link's site, its Manufacturer field."""
    out = set()
    for k, v in (info.get("fields") or {}).items():
        key, v = _norm(k), str(v).strip()
        if key == DATASHEET_KEY and RS.DATASHEET_URL.fullmatch(v):
            out.add(RC.datasheet_host(v)["manufacturer"])
        elif key in MAKER_KEYS:
            out.add(RC.maker_named(v))
    return out - {None}


def match_table(info: dict, tables: dict):
    """(table entry, None), (None, why-not) or (None, None) for a part's names against tables: the
    tables every matching name matches; of several (one part number, different makers), the one by
    the maker the part's Datasheet or Manufacturer field names."""
    rules: dict = {}                                    # (token, rule) -> the tables that have it
    for key, e in tables.items():
        for pair in e["rules"].items():
            rules.setdefault(pair, []).append(key)
    hits = {}
    for n in part_names(info):
        keys = {k for pair in _lead(n, rules) for k in rules[pair]}
        if keys:
            hits[n] = keys
    if not hits:
        return None, None
    common = set.intersection(*hits.values())
    if not common:
        return None, "names match different register tables: " + "; ".join(
            f"{n} -> {', '.join(Path(tables[k]['path']).name for k in sorted(ks))}" for n, ks in hits.items())
    if len(common) > 1:
        makers = part_makers(info)
        chosen = {k for k in common if tables[k]["maker"] in makers}
        if len(chosen) != 1:
            return None, (f"{'/'.join(hits)} is the part number of more than one maker's register table ("
                          + ", ".join(f"{Path(tables[k]['path']).name}: {tables[k]['maker'] or 'maker unknown'}"
                                      for k in sorted(common))
                          + f"); the part's fields name {', '.join(sorted(makers)) or 'no maker'}: give a Manufacturer "
                            "field or the maker's Datasheet link")
        common = chosen
    return tables[common.pop()], None


def _table_spec(t: dict) -> dict:
    """A table in the shape of a catalogue class, for the bus and address readers."""
    spec = {"bus": [t["bus"]], "straps": t.get("straps") or []}
    if "i2c_address" in t:
        spec["i2c_base"] = RS.num(t["i2c_address"])
    return spec


# ----------------------------------------------------------------------------- the MCU's pin functions
def _mcu_roles(schematic: str, S, fw: dict | None) -> dict:
    """MCU pin number -> {(instance, line)} it can take; the firmware's choice alone where it has one."""
    from .firmware import _role, pin_name
    info = S.parts[S.mcu]
    alts = pin_alternates(schematic, str(info.get("lib", "")))
    roles: dict = _named_roles(S) if _wires(S) else {}
    for num, d in info.get("pins", {}).items():
        fns = set(alts.get(num, ())) | set(re.split(r"[/\s]+", str(d.get("name", ""))))
        rs = {r for r in (_role(f) for f in fns if f) if r}
        if rs:
            roles[num] = rs
    for pin, d in (fw or {}).get("pins", {}).items():
        p = pin_name(pin)
        if p in S.gpio:
            num = S.gpio[p][0]
            if d.get("role"):
                roles[num] = {tuple(d["role"])}
            else:
                roles.pop(num, None)
    return roles


def _wires(S) -> str | None:
    """The class that stands for a bus's wires, for an MCU whose serial blocks go to any pin: parts are found there by the pins the firmware chooses."""
    from .firmware import renode_cpu
    from .chip_platforms import index
    return next((w for n in S.part_names if (w := index().get(renode_cpu(n), {}).get("wires"))), None)


def _named_roles(S) -> dict:
    """The same where no pin has a function of its own: what the nets are called. SENSOR_SCL and SENSOR_SDA are one bus, DISP_SCK and DISP_MOSI another."""
    from .firmware import LINE_ALIAS
    buses: dict = {}
    for num, d in S.parts[S.mcu].get("pins", {}).items():
        words = re.findall(r"[A-Z0-9]+", str(d.get("net", "")).upper().rpartition("/")[2])
        for i, w in enumerate(words):
            line = {"SCLK": "SCK"}.get(w) or LINE_ALIAS.get(w)
            kind = "I2C" if line in I2C_LINES else "SPI" if line in ("SCK", "MOSI", "MISO") else None
            if kind:
                buses.setdefault((kind, *words[:i], *words[i + 1:]), {}).setdefault(line, []).append(num)
    return {num: {(f"{bus[0]}{i}", line)} for i, (bus, lines) in enumerate(sorted(buses.items())) for line, nums in lines.items() for num in nums}


def _kind(inst: str) -> str:
    from .firmware import _bus_class
    return {"I2C": "i2c", "SPI": "spi"}.get(_bus_class(inst), "")


def controllers(cpu: str | None) -> dict | None:
    """{controller: 'i2c', 'spi' or 'i2c spi' (one that the firmware can use as either)} of a CPU file, or None."""
    from .chip_platforms import index
    return (index().get(cpu) or {}).get("buses") or catalogue()["cpus"].get(cpu)


def _controller(inst: str, cpu: str | None):
    """Renode's name for an MCU bus instance (I2C1 -> i2c1, TWIM0 -> twi0 on nRF), or (None, why)."""
    kind, num = _kind(inst), re.search(r"\d*$", inst).group()     # I2C1 -> 1, not 21
    ctrls = controllers(cpu)
    if ctrls is None:
        return f"{kind}{num}", None
    hit = ([n for n in (f"{kind}{num}",) if kind in ctrls.get(n, "").split()]        # i2c1 itself before i2cfmp1
           or [n for n, k in ctrls.items() if kind in k.split() and re.fullmatch(rf"[a-z0-9]*[a-z]{num}", n)])
    if len(hit) == 1:
        return hit[0], None
    return None, f"Renode's {cpu} has no model of {inst} (it has {', '.join(sorted(n for n, k in ctrls.items() if kind in k.split())) or 'none'})"


# ----------------------------------------------------------------------------- the part on the board
def _pin_tokens(name: str) -> list[str]:
    raw = str(name).replace("~{", "").replace("}", "")
    toks = [_norm(t) for t in re.split(r"[/\s,]+", raw) if _norm(t)]
    return toks + [_norm(raw)] if _norm(raw) not in toks else toks


def _mcu_pins_on(S, net: str):
    """MCU pin numbers on net, or across a series resistor from it."""
    return [p for n, _ in S.through_r(net) for r, p in S.nets.get(n, []) if r == S.mcu]


def _bus_of(S, ref: str, roles: dict):
    """(instance, {line: [part pin numbers]}) of the one complete MCU bus the part is on, or
    (None, why) -- why None when the part is on no MCU bus line at all."""
    seen: dict = {}
    for num, d in S.parts[ref].get("pins", {}).items():
        net = d.get("net", "")
        if not net or S.supply(net):
            continue
        for mp in _mcu_pins_on(S, net):
            for inst, line in roles.get(mp, ()):
                seen.setdefault(inst, {}).setdefault(line, []).append(num)
    if not seen:
        return None, None
    full = [i for i, ls in seen.items()
            if (_kind(i) == "i2c" and all(x in ls for x in I2C_LINES))
            or (_kind(i) == "spi" and "SCK" in ls and ("MOSI" in ls or "MISO" in ls))]
    if len(full) == 1:
        return full[0], seen[full[0]]
    if len(full) > 1:
        return None, f"on more than one MCU bus ({', '.join(sorted(full))}): give the firmware pin map"
    part = ", ".join(f"{i} {'+'.join(sorted(ls))}" for i, ls in sorted(seen.items()))
    return None, f"not on a complete MCU bus (reaches {part})"


def _level(S, ref: str, net: str, bus_nets: dict):
    """GND / VCC / SDA / SCL for a strap pin's net, or None for a signal."""
    from .firmware import _ground, _head
    for line, n in bus_nets.items():
        if net == n:
            return line
    if _ground(net):
        return "GND"
    if S.supply(net):
        return "VCC"
    rails = set()
    for r, _ in S.nets.get(net, []):
        if r == ref:
            continue
        ns = S.two_pin(r)
        if _head(r) != "R" or not ns:
            return None
        far = ns[1] if ns[0] == net else ns[0]
        rails.add("GND" if _ground(far) else "VCC" if S.supply(far) else None)
    return rails.pop() if len(rails) == 1 and None not in rails else None


def _field(info: dict, keys) -> str | None:
    for k, v in (info.get("fields") or {}).items():
        if _norm(k) in keys and str(v).strip():
            return str(v).strip()
    return None


def _written_addr(text: str, c: dict):
    """(address, None) or (None, why) of an address field. Without 0x, "48" can be 0x48 or 48 = 0x30: the one that the part can have
    is meant, and where that settles nothing, the field has to say it."""
    try:
        both = {int(text, 0)} if re.match(r"0[xob]", text, re.I) else {int(text, 16), *([int(text)] if text.isdecimal() else [])}
    except ValueError:
        return None, f"I2C address field {text!r} is not a number"
    both = {a for a in both if 0 <= a <= MAX_I2C_ADDR}
    if not both:
        return None, f"I2C address field {text} is not a 7-bit address"
    if len(both) > 1:
        can = {c["i2c_base"]} if "i2c_base" in c else set()
        for st in [*c.get("straps", []), *([{"add": {i: v["add"] for i, v in enumerate(c[VARIANTS])}}] if VARIANTS in c else [])]:
            can = {a + n for a in can for n in {0, *st["add"].values()}}
        both = both & can or both
    if len(both) > 1:
        return None, f"I2C address field {text!r} can be 0x{text} or {int(text)} (0x{int(text):X}): write it with 0x"
    return both.pop(), None


def _i2c_addr(S, ref: str, cls: str, bus_nets: dict, many: bool, spec: dict | None = None):
    """(address, None) or (None, why). spec: a register table's (_table_spec) in place of cls's."""
    info = S.parts[ref]
    f = None if many else _field(info, ADDR_KEYS)
    c = catalogue()["classes"][cls] if spec is None else spec
    if f is not None:
        return _written_addr(f, c)
    if "i2c_base" not in c:
        return None, f"I2C address of {cls} unknown: add an I2C_ADDR field"
    addr = c["i2c_base"]
    if VARIANTS in c:
        names = [_split(n)[0] for n in part_names(info)]
        adds = {v["add"] for v in c[VARIANTS] for n in names if re.match(v["re"], n)}
        if len(adds) != 1:
            return None, (f"{cls}: the part number sets the I2C address and "
                          f"{'names no' if not adds else 'names more than one'} known variant: add an I2C_ADDR field")
        addr += adds.pop()
    pins = info.get("pins", {})
    for st in c.get("straps", []):
        want = [st["pin"], *st.get(PIN_ALIASES, [])]
        hit = [(num, d) for num, d in pins.items() if any(w in _pin_tokens(d.get("name", "")) for w in want)]
        if not hit:
            return None, f"no address pin {st['pin']} on the symbol: add an I2C_ADDR field"
        num, d = hit[0]
        lv = _level(S, ref, d.get("net", ""), bus_nets)
        if lv is None or lv not in st["add"]:
            return None, f"address pin {d.get('name')} ({ref}.{num}) on {d.get('net') or 'nothing'}: not tied to a level"
        addr += st["add"][lv]
    return addr, None


def _mbit_in_name(name: str, tok: str) -> float | None:
    """Density in Mbit the part number gives after the family token (MX25R3235F -> 32, MT25QL01G -> 1024), or None."""
    s, _ = _split(name)
    pat = "".join("[A-Z0-9]" if c == "x" else re.escape(c) for c in tok)
    m = re.match(pat + r"[A-Z]?(\d+)(G?)", s)
    if not m:
        return None
    digits = m.group(1)
    for code, mbit in DENSITY_CODES.get(tok, {}).items():
        if digits.startswith(code):
            return mbit
    if digits[0] == "0" and m.group(2):         # 01G, 02G: gigabits
        return int(digits) * 1024 or None
    for n in range(len(digits), 0, -1):
        v = int(digits[:n])
        if v > 0 and v & (v - 1) == 0:
            return v
    return None


def _size_bytes(text: str) -> int | None:
    m = re.fullmatch(r"\s*(0x[0-9A-Fa-f]+|\d+)\s*(?:([KMG])i?(B|b|bit)?|(B|bytes?))?\s*", text)
    if not m:
        return None
    n = int(m.group(1), 0)
    if m.group(2):
        if not m.group(3):
            return None                      # 16M: bits or bytes? not guessed
        n *= UNIT_SCALE[m.group(2)]
        return n // BITS_PER_BYTE if m.group(3) in ("b", "bit") else n
    return n


def _params(S, ref: str, cls: str, tok: str, name: str):
    """(['    param: value', ...], [extra repl lines], None) or (None, None, why)."""
    c = catalogue()["classes"][cls]
    info = S.parts[ref]
    why = None
    for ctor in sorted(c["ctors"], key=lambda k: sum(r for _, r in k)):
        lines, extra, why = [], [], None
        for p, req in ctor:
            if not req:
                continue
            if p == MEM_PARAM:
                f = _field(info, SIZE_KEYS)
                size = _size_bytes(f) if f else None
                if size is None and f is None:
                    mb = next((m for m in (_mbit_in_name(n, tok) for n in part_names(info)) if m), None)
                    size = int(mb * UNIT_SCALE["M"]) // BITS_PER_BYTE if mb else None
                if not size:
                    why = f"{cls} needs {MEM_PARAM}: memory size unknown (add a Size field, e.g. 128Mbit)"
                    break
                extra += [f"{name}_mem: Memory.MappedMemory", f"    size: {hex(size)}", ""]
                lines.append(f"    {p}: {name}_mem")
                continue
            enum = next(((k, v) for k, v in c.get("enums", {}).items() if k.lower() == p.lower()), None)
            member = None
            if enum:
                ns = [_split(n)[0] for n in part_names(info)]
                member = next((m for m in sorted(enum[1], key=len, reverse=True)
                               if any(n.startswith(_norm(m)) for n in ns)), None)
            if member is None:
                why = f"{cls} needs {p}" + (f" (one of {', '.join(enum[1])}): none is this part" if enum else "")
                break
            lines.append(f"    {p}: {enum[0]}.{member}")
        if why is None:
            return lines, extra, None
    return None, None, why or f"{cls} has no constructor"


def _irqs(S, ref: str, cls: str):
    """[(output, mcu pin name)] for the class's interrupt outputs wired to MCU GPIOs."""
    from .firmware import _renode_port, pin_name
    outs = catalogue()["classes"][cls]["outputs"]
    pins = S.parts[ref].get("pins", {})
    by_tok = {}
    for num, d in pins.items():
        for t in _pin_tokens(d.get("name", "")):
            by_tok.setdefault(t, []).append(num)
    int_pins = sorted({n for t, ns in by_tok.items() if t.startswith(INT_PIN_PREFIXES) for n in ns})
    int_outs = [o for o in outs if any(w in _norm(o).replace("INTERRUPT", "INT") for w in INT_OUT_WORDS)]
    got = []
    for o in outs:
        key = _norm(o).replace("INTERRUPT", "INT")
        num = by_tok.get(key, [None])[0] if len(by_tok.get(key, [])) == 1 else None
        if num is None and o in int_outs and len(int_outs) == 1 and len(int_pins) == 1:
            num = int_pins[0]
        if num is None:
            continue
        net = pins[num].get("net", "")
        for mp in _mcu_pins_on(S, net) if net and not S.supply(net) else []:
            pn = pin_name(S.pin(S.mcu, mp).get("name"))
            if pn and _renode_port(pn):
                got.append((o, pn))
                break
    return got


# ----------------------------------------------------------------------------- the whole board
def renode_parts(schematic: str, mcu: str | None = None, firmware: str | None = None,
                 cpu: str | None = None, register_tables=None, chips: dict | None = None) -> dict:
    """Renode .repl entries for the board's external parts Renode has models of, or a register
    table for, or that are one of chips (silicon.renode.load_chips). mcu: the MCU's ref (found by itself if None); firmware: its pin file (as
    check_firmware_pins), which settles the bus a pin is used as; cpu: the Renode CPU file stem
    (from the MCU's part name if None), for the controller names; register_tables: more tables
    (load_register_tables' extra). Returns {attached: [{ref, cls, bus, addr, line, ...; a part from
    a table also model: 'register_table', table: its path, datasheet; one of chips model: 'own_chip', chip: its
    chip.json}], not_modelled: [{ref, why}],
    differs: [what an attached part's model does unlike the part, as text],
    lines: the repl text lines (devices, memories, SPI multiplexers), gpio: {port: [[pin, target]]}
    to merge into the GPIO port entries (SPI chip selects)}."""
    from .firmware import _Sch, _head, _ident, _renode_port, CONNECTOR_PREFIXES, pin_name, read_firmware, renode_cpu
    from ..silicon import renode as own
    S = _Sch(schematic, mcu, fitted=True)
    fw = read_firmware(firmware) if firmware else None
    if cpu is None:
        cpu = next((renode_cpu(n) for n in S.part_names if renode_cpu(n)), None)
    roles = _mcu_roles(schematic, S, fw)
    tables = load_register_tables(schematic, register_tables)
    attached, not_modelled, extra = [], [], []
    outputs = {p for p, d in fw["pins"].items() if d["dir"] in ("out", "periph")} if fw else None
    pins_of: dict = {}                     # own chip's ref -> silicon.renode.wire's answer
    taken: dict = {}                       # (bus, addr) -> ref
    spi: dict = {}                         # controller -> [device dicts]
    wires, buses_of = _wires(S), {}        # {the wires' name: the MCU's pins on them}
    screens, on_pins = [], {}              # displays read straight from the pins, and {port: [[pin, target]]} of theirs
    for ref in sorted(S.parts):
        info = S.parts[ref]
        if ref == S.mcu or ref.startswith("#") or _head(ref) in NOT_ICS or _head(ref) in CONNECTOR_PREFIXES and not _screen(info):
            continue
        table, why = match_table(info, chips or {})
        if table:                                       # the caller named it: it wins over the rest
            tok, classes = table_token(table["table"]["part"]), [f"{own.NAMESPACE}.{own.class_name(table['table']['part'])}"]
        elif why is None:
            tok, classes, why = match_part(info)
            if tok is None and why is None:             # a Renode class always wins over a table
                table, why = match_table(info, tables)
                if table:
                    tok, classes = table_token(table["table"]["part"]), [RS.repl_type(table["table"])]
        inst, lines_of = _bus_of(S, ref, roles)
        chip = own.wire(S, ref, table["chip"], outputs) if table and "chip" in table else None
        if chip:
            pins_of[ref] = chip
            not_modelled += [{"ref": ref, "why": w} for w in chip["notes"]]
            if table["table"]["bus"] is None:           # no bus: it stands on a port its pins are on, or on any
                attached.append({"ref": ref, "cls": classes[0], "bus": chip["port"] or "gpioPortA", "addr": own.FREE_LINE + len(pins_of),
                                 "name": _ident(ref), "body": chip["lines"], "mem": [], "model": OWN_CHIP, "chip": table["path"]})
                continue
        if why:
            not_modelled.append({"ref": ref, "why": why})
            continue
        if tok is not None and not table and _screen(info) and catalogue()["classes"][classes[0]]["bus"] == ["gpio"]:
            lines, why = _on_pins(S, info, catalogue()["classes"][classes[0]]["pins"])
            if why:
                not_modelled.append({"ref": ref, "why": why})
                continue
            screens.append(ref)
            attached.append({"ref": ref, "cls": catalogue()["classes"][classes[0]]["renode"], "bus": lines[0][0], "addr": own.FREE_LINE - len(screens),
                             "name": _ident(ref), "body": [], "mem": [], **_own_model(classes[0])})
            for port, n, pin in lines:
                on_pins.setdefault(port, []).append([n, f"{_ident(ref)}@{pin}"])
            continue
        if tok is None:
            names = [_pin_tokens(info["pins"][n].get("name", "")) for ns in lines_of.values() for n in ns] if inst else []
            if inst and not all(ASYNC_NAMES & set(t) for t in names):
                not_modelled.append({"ref": ref, "why": f"no Renode model or register table for "
                                     f"{info.get('value') or ref} on {inst}"})
            continue
        spec = _table_spec(table["table"]) if table else None
        what = f"register table {Path(table['path']).name}" if table else ", ".join(classes)
        if inst is None:
            not_modelled.append({"ref": ref, "why": f"matches {what} but " +
                                 (lines_of or "is on no MCU I2C/SPI bus")})
            continue
        kind = _kind(inst)
        buses = {c: (spec or catalogue()["classes"][c])["bus"] for c in classes}
        ok = [c for c in classes if kind in buses[c]]
        if not ok:
            who = what if table else f"Renode's {what}"
            not_modelled.append({"ref": ref, "why": f"on {inst} ({kind.upper()}); {who} "
                                 f"speaks {'/'.join(sorted({b.upper() for c in classes for b in buses[c]}))} only"})
            continue
        if wires:
            ctrl, why = f"wires_{inst.lower()}", None
            by_line = {line: pin_name(S.pin(S.mcu, n).get("name")) for n, rs in roles.items() for i, line in rs if i == inst}
            buses_of[ctrl] = " ".join(by_line.get(ln) or "-" for ln in (I2C_LINES if kind == "i2c" else ("SCK", "MOSI", "MISO")))
        else:
            ctrl, why = _controller(inst, cpu)
        if why:
            not_modelled.append({"ref": ref, "why": why})
            continue
        if kind == "spi" and len(ok) > 1:
            not_modelled.append({"ref": ref, "why": f"one SPI part, several Renode classes ({', '.join(ok)}): chip selects not mapped"})
            continue
        bus_nets = {ln: info["pins"][ns[0]].get("net", "") for ln, ns in lines_of.items()}
        part_out = []
        for cls in ok:
            name = _ident(ref) + ("" if len(ok) == 1 else "_" + cls.rpartition(".")[2].split("_")[-1].lower())
            params, mem, why = ([], [], None) if table else _params(S, ref, cls, tok, name)
            if why:
                break
            d = {"ref": ref, "cls": cls, "bus": ctrl, "addr": None, "name": name}
            if kind == "i2c":
                addr, why = _i2c_addr(S, ref, cls, bus_nets, len(ok) > 1, spec)
                if why:
                    break
                if (ctrl, addr) in taken:
                    why = f"{ctrl} address {hex(addr)} already taken by {taken[(ctrl, addr)]}"
                    break
                d["addr"] = addr
            irq = [] if table else _irqs(S, ref, cls)    # a generated model has no interrupt outputs
            body = params + [f"    {o} -> {_renode_port(p)[0]}@{_renode_port(p)[1]}" for o, p in irq]
            d.update(irq={o: p for o, p in irq}, body=body, mem=mem)
            if chip:
                wired, notes, why = own.spi_lines(chip, lines_of, ctrl)
                if why:
                    break
                control, uncompared = own.spi_control(cpu, ctrl)
                not_modelled += [{"ref": ref, "why": w} for w in notes + uncompared]
                d.update(model=OWN_CHIP, chip=table["path"], releases=chip["releases"], body=control + wired + chip["lines"])
            elif cls in _boardmans():
                d.update(cls=catalogue()["classes"][cls]["renode"], **_own_model(cls))
            elif table:
                d.update(model=REGISTER_TABLE, table=table["path"], datasheet=table["table"]["datasheet"])
            part_out.append(d)
        if why:
            not_modelled.append({"ref": ref, "why": why})
            continue
        for d in part_out:
            if kind == "i2c":
                taken[(ctrl, d["addr"])] = ref
                attached.append(d)
            else:
                cs = [chip["spi"]["cs"]] if chip else [n for n, p in info["pins"].items()
                                                if any(t in CS_NAMES for t in _pin_tokens(p.get("name", "")))]
                d["cs"] = None
                if len(cs) == 1:
                    net = info["pins"][cs[0]].get("net", "")
                    from .firmware import _ground, pin_name
                    if _ground(net):
                        d["cs"] = "GND"
                    else:
                        mp = [pin_name(S.pin(S.mcu, p).get("name")) for p in _mcu_pins_on(S, net)] if net else []
                        mp = [p for p in mp if p and _renode_port(p)]
                        d["cs"] = mp[0] if mp else None
                if d["cs"] is None:
                    not_modelled.append({"ref": ref, "why": f"SPI chip select of {ref} not wired to an MCU GPIO or GND"})
                    continue
                spi.setdefault(ctrl, []).append(d)
    gpio: dict = {}
    for ctrl, devs in sorted(spi.items()):
        if len(devs) > 1:
            not_modelled += [{"ref": d["ref"], "why": f"it drives MISO of {ctrl} also while another part is selected (its miso is an output): "
                              "on a real board that needs a tri-state buffer, or an inout that the chip releases"}
                             for d in devs if d.get("model") == OWN_CHIP and not d["releases"]]
        if len(devs) == 1 and devs[0]["cs"] == "GND":
            attached.append(devs[0])
            continue
        tied = [d for d in devs if d["cs"] == "GND"]
        for d in tied:
            not_modelled.append({"ref": d["ref"], "why": f"CS tied to GND but {ctrl} has other devices"})
        devs = [d for d in devs if d["cs"] != "GND"]
        if not devs:
            continue
        mux = f"{ctrl}_cs"
        extra += [f"{mux}: {MUX_CLASS} @ {ctrl}", "    init:"]
        extra += [f"        SetActiveLow {i}" for i in range(len(devs))] + [""]
        for i, d in enumerate(devs):
            d.update(bus=mux, addr=i, path=f"{_on_bus(ctrl, buses_of)}.{mux}.{d['name']}")
            port, n = _renode_port(d["cs"])
            gpio.setdefault(port, []).append([n, f"{mux}@{i}"])
            attached.append(d)
    for port, conns in on_pins.items():
        gpio.setdefault(port, []).extend(conns)
    simulated = {d["ref"] for d in attached}
    for ref in sorted(set(pins_of) & simulated):
        for port, conns in pins_of[ref]["gpio"].items():
            gpio.setdefault(port, []).extend([n, f"{_ident(ref)}@{pin}"] for n, pin in conns)
    lines = []
    for n, (name, pins) in enumerate(sorted(buses_of.items())):
        lines += [f"{name}: {wires} @ {WIRES_PORT} {FREE_WIRES + n}", f"    port: {WIRES_PORT}", f'    {"i2c" if len(pins.split()) == 2 else "spi"}: "{pins}"', ""]
    for d in attached:
        if d["cls"] in MENDED:
            d["cls"], d["code"] = MENDED[d["cls"]][0], (DATA.parent / "renode" / MENDED[d["cls"]][1]).resolve().as_posix()
        d.setdefault("path", f"{_on_bus(d['bus'], buses_of)}.{d['name']}")   # the monitor's name for it (run_firmware inputs)
        at = f"{d['bus']}" + ("" if d["addr"] is None else f" {hex(d['addr'])}" if d["cls"] != MUX_CLASS and _kind_of(d) == "i2c" else f" {d['addr']}")
        d["line"] = "\n".join([f"{d['name']}: {d['cls']} @ {at}"] + d["body"])
        lines += d["line"].split("\n") + [""] + d["mem"]
    lines += extra
    out = [{k: v for k, v in d.items() if k not in ("body", "mem", "name") and v not in (None, {})} | {"addr": d["addr"]}
           for d in attached]
    differs = [f"{d['ref']}: {why}" for d in attached for cls, pat, why in DIFFERS
               if d["cls"] == cls and any(pat.match(_split(n)[0]) for n in part_names(S.parts[d["ref"]]))]
    # of a model made from a register table: what it leaves out, in the table's own words
    for d in attached:
        t = next((e["table"] for e in tables.values() if e["path"] == d.get("table")), None)
        used = [x.get("name", "") for n, x in S.parts[d["ref"]].get("pins", {}).items() if S.wired(x.get("net", "").lstrip("/"), n)]
        if left := " ".join(why for pins, why in (t or {}).get("lacks", {}).items() if not pins or any(re.fullmatch(pins, n, re.I) for n in used)):
            differs.append(f"{d['ref']} ({t['part']}, simulated from its register table): {left}")
    return {"attached": out, "not_modelled": not_modelled, "differs": differs, "lines": lines, "gpio": gpio}


def _on_bus(bus: str, wires: dict) -> str:
    return f"sysbus.{WIRES_PORT}.{bus}" if bus in wires else f"sysbus.{bus}"


def _boardmans() -> set:
    return {n for n, c in catalogue()["classes"].items() if "screen" in c}


def _own_model(cls: str) -> dict:
    c = catalogue()["classes"][cls]
    return {"code": (DATA.with_name("renode") / c["code"]).resolve().as_posix(), "screen": c["screen"]}


def _screen(info: dict) -> bool:
    """Whether a part is a display boardman has a model of; a module on a pin header is named in the header's value."""
    return bool(set(match_part(info)[1] or ()) & _boardmans())


def _on_pins(S, info: dict, inputs: dict) -> tuple[list, str | None]:
    """([(port, its pin, the model's input)], None) of a part read straight from the MCU's pins, or (.., why not)."""
    from .firmware import _renode_port, pin_name
    out = []
    for number, names in inputs.items():
        for num, d in info.get("pins", {}).items():
            named = str(d.get("name", "")).upper() not in ("", "~") and not re.fullmatch(r"(?i)pin_?\d+", str(d.get("name", "")))
            if not (any(t in names[:-1] for t in _pin_tokens(d.get("name", ""))) if named else num == names[-1]):
                continue
            at = [p for mp in _mcu_pins_on(S, d.get("net", "")) if d.get("net") and not S.supply(d["net"])
                  if (p := _renode_port(pin_name(S.pin(S.mcu, mp).get("name")) or ""))]
            out += [(*at[0], int(number))] if at else []
    have = {n for _, _, n in out}
    if not {0, 2} <= have or not {7, 8, 9, 10} <= have:
        return [], f"{info.get('value')}: its RS, E and D4 to D7 have to be on pins of the microcontroller"
    return out, None


def _kind_of(d: dict) -> str:
    return "spi" if "cs" in d or d.get("model") == OWN_CHIP else "i2c"
