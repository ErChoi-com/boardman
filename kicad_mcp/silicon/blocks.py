"""Chips made of ready blocks: chip.json's `blocks` -> the Verilog that joins them, their registers for the firmware, and a test.py to fill in.

  "blocks": {"buttons": {"use": "inputs", "N": 8}, "guard": {"use": "guard", "MS": 500},
             "servo": {"use": "servo", "safe": "guard.silent"}, "queue": {"use": "events"}}

Each block is a small chip of its own in data/silicon/blocks/<name> (or in any folder of the user's: `use` is then its path), with its
sentences and tests, and the same check as any chip. Its chip.json says under `block` what of it goes where:
  parameters  {name: {is, least, most | one_of, clocks (that many of the clock for each), says} | "clock" (the chip's hz) | "sources" (how many events there are)}
  pins        {port: what the chip's pin is called after the block's own name; "" for only that name}
  registers   [{name, port, bits, count?, write?, reset?, read?: a port that is 1 for one clock when it has been read and was not 0, signed?, says}]
  events      [{name, port, count?}]: ports that are 1 for one clock. A block with `takes_events` (a port) puts them in order
  joins       {port: the level it has, or the "block.port" it is joined to, unless the chip says otherwise}, gives: [ports for such joins]
The registers are read and written through one more block, the host (host_spi). Address 0 is a number made from the list of
registers, so that firmware can tell that chip and header belong together.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .build import build
from .description import Description, IDENTIFIER, load

HERE = Path(__file__).parents[1] / "data" / "silicon" / "blocks"
HOST = "host_spi"                   # the only one so far. Another needs the ports address, load, value, taken, taken_address, sent, write, data, active
HOST_PINS = {"sck": "input", "mosi": "input", "miso": "output", "cs_n": "input"}
SPI = {"sck": "sck", "mosi": "mosi", "miso": "miso", "cs": "cs_n", "mode": 0}
SPI_PART = 10                       # SCK's rate in the simulation: the clock's by this. The host needs 8 or more
FOLDER = "blocks"                   # beside the chip.json: copies of the blocks it uses
MADE = "// Made by boardman from chip.json's `blocks`. Change those and create it again; your own Verilog goes in a block of your own."
READ, LAST = 0x80, 0x7F
FIELDS = {"says", "parameters", "pins", "registers", "events", "takes_events", "joins", "gives", "least_hz", "whole_mhz"}
INSIDE = {"address", "taken_address", "load", "taken", "write", "active", "data", "sent", "value", "held", "unused"}     # what the joined module calls its own wires: not for a block whose pin has just its name
RESERVED = {"clk", "rst_n", *HOST_PINS, "host"}


@dataclass
class Block:
    name: str                       # in the chip
    folder: Path
    top: str
    says: dict                      # its chip.json's `block`
    values: dict                    # its parameters
    joined: dict                    # {port: 0 | 1 | "block.port"}
    sources: tuple
    extra: dict = field(default_factory=dict)       # {port: Verilog}


@dataclass(frozen=True)
class Register:
    name: str                       # servo_width
    says: str
    block: str
    port: str
    address: int
    bits: int                       # of one
    count: int
    write: bool
    reset: int
    read: str | None
    signed: bool

    @property
    def bytes(self) -> int:
        return -(-self.bits // 8)


def known() -> dict[str, str]:
    """{name: what it is} of the blocks that come with boardman."""
    return {f.parent.name: json.loads(f.read_text(encoding="utf-8"))["block"]["says"] for f in sorted(HERE.glob("*/chip.json")) if f.parent.name != HOST}


def ready(desc: Description) -> list[str]:
    """The ready blocks among a chip's sources, as they came: their own tests are run when boardman is."""
    return [f.stem for f in desc.sources if (HERE / f.stem / f.name).is_file() and (HERE / f.stem / f.name).read_bytes() == f.read_bytes()]


def _span(p: dict) -> str:
    return " or ".join(map(str, p["one_of"])) if "one_of" in p else f"{p['least']} to {p['most']}"


def about(name: str) -> dict:
    """What a caller needs to use the block."""
    says = json.loads((HERE / name / "chip.json").read_text(encoding="utf-8"))["block"]
    can = {k: f"{p['says']} ({p['is']}; {_span(p)})" for k, p in says.get("parameters", {}).items() if isinstance(p, dict)}
    return {"is": says["says"], **({"settings": can} if can else {}), **({"registers": [r["name"] for r in says["registers"]]} if "registers" in says else {}),
            **({"events": [e["name"] for e in says["events"]]} if "events" in says else {}), **({"joins": says["joins"]} if "joins" in says else {}), **({"gives": says["gives"]} if "gives" in says else {})}


def _block(name: str, asked: dict, hz: int, beside: Path) -> Block:
    if not IDENTIFIER.fullmatch(name) or not name.islower() or "__" in name or name in RESERVED:
        raise ValueError(f"blocks: {name!r} can't be a block's name: small letters, digits and _, and not {', '.join(sorted(RESERVED))}")
    if not isinstance(asked, dict) or not isinstance(use := asked.get("use"), str):
        raise ValueError(f'blocks.{name} must be an object with use, such as {{"use": "inputs", "N": 8}}, got {asked!r}')
    folder = next((f for f in (HERE / use, beside / use, Path(use)) if (f / "chip.json").is_file()), None)
    if folder is None or use == HOST:
        raise ValueError(f"blocks.{name}.use: there is no block {use!r}. There are {', '.join(known())}, or the folder of one of your own")
    d = load(folder)
    says = d.block
    if not says:
        raise ValueError(f"{d.path} is a chip and no block: it has no `block`")
    if unknown := set(says) - FIELDS:
        raise ValueError(f"{d.path}: block has unknown fields: {', '.join(sorted(unknown))}")
    if hz < says.get("least_hz", 0) or says.get("whole_mhz") and hz % 1_000_000:
        raise ValueError(f"blocks.{name}: {use} needs a clock of whole MHz" if says.get("whole_mhz") else f"blocks.{name}: {use} needs a clock of {says['least_hz']} Hz or more")
    values, joined = {}, dict(says.get("joins", {}))
    can = says.get("parameters", {})
    for k, v in asked.items():
        if k == "use":
            continue
        if k in joined:
            joined[k] = v
        elif isinstance(can.get(k), dict):
            p = can[k]
            if isinstance(v, bool) or not isinstance(v, int) or ("one_of" in p and v not in p["one_of"]) or not p.get("least", v) <= v <= p.get("most", v):
                raise ValueError(f"blocks.{name}.{k} ({p['says']}) must be {_span(p)}, got {v!r}")
            values[k] = v
        else:
            raise ValueError(f"blocks.{name}: {use} has no {k!r}; it has {', '.join([*(n for n, p in can.items() if isinstance(p, dict)), *joined]) or 'nothing to set'}")
    for k, p in can.items():
        values.setdefault(k, hz if p == "clock" else p if p == "sources" else p["is"])
    for k, p in can.items():
        if isinstance(p, dict) and hz < p.get("clocks", 0) * values[k]:
            raise ValueError(f"blocks.{name}.{k} ({p['says']}): {values[k]} needs a clock of {p['clocks'] * values[k]} Hz or more, and it is {hz}")
    return Block(name, folder, d.top, says, values, joined, d.sources)


def _number(b: Block, v) -> int:
    return b.values[v] if isinstance(v, str) else v


def registers(blocks: list[Block]) -> list[Register]:
    out, at = [], 1
    for b in blocks:
        for r in b.says.get("registers", []):
            bits, count = _number(b, r["bits"]), _number(b, r.get("count", 1))
            reg = Register(f"{b.name}_{r['name']}", r.get("says", ""), b.name, r["port"], at, bits, count, bool(r.get("write")), r.get("reset", 0), r.get("read"), bool(r.get("signed")))
            if reg.read and (bits > 8 or count > 1):
                raise ValueError(f"{b.folder}: register {r['name']} can't be cleared by reading: only one of 8 bits or fewer can")
            if reg.signed and bits not in (8, 16, 32):
                raise ValueError(f"{b.folder}: register {r['name']} is signed, so it must have 8, 16 or 32 bits, got {bits}")
            out.append(reg)
            at += reg.bytes * count
    if at - 1 > LAST:
        raise ValueError(f"blocks: their registers need {at - 1} addresses, and there are {LAST}")
    return out


def sources(blocks: list[Block]) -> list[tuple[str, str]]:
    """[(the event's name for the firmware, its wire)], in the order of their numbers from 1."""
    out = []
    for b in blocks:
        for e in b.says.get("events", []):
            n = _number(b, e.get("count", 1))
            out += [(f"{b.name}{'' if 'count' not in e else i}_{e['name']}", f"{b.name}_{e['port']}{'' if 'count' not in e else f'[{i}]'}") for i in range(n)]
    return out


def number_of(regs: list[Register], events: list) -> int:
    """What address 0 reads: 1 to 255, another for another list of registers or events."""
    told = [(r.name, r.address, r.bits, r.count, r.write, r.reset) for r in regs] + [e[0] for e in events]
    return hashlib.sha256(repr(told).encode()).digest()[0] or 1


def plan(asked: dict, hz: int, beside: Path) -> list[Block]:
    if not isinstance(asked, dict) or not asked:
        raise ValueError(f'blocks must be an object of named blocks, such as {{"buttons": {{"use": "inputs"}}}}, got {asked!r}')
    blocks = [_block(n, a, hz, beside) for n, a in asked.items()]
    by = {b.name: b for b in blocks}
    takers = [b for b in blocks if b.says.get("takes_events")]
    if len(takers) > 1:
        raise ValueError(f"blocks: only one can take the events, and there are {', '.join(b.name for b in takers)}")
    happen = sources(blocks)
    for b in takers:
        if not happen:
            raise ValueError(f"blocks.{b.name}: no other block tells it anything")
        if len(happen) > 255:
            raise ValueError(f"blocks.{b.name}: {len(happen)} different events, and there are numbers for 255")
        for k, p in b.says.get("parameters", {}).items():
            if p == "sources":
                b.values[k] = len(happen)
    for b in blocks:
        for port, to in b.joined.items():
            if to in (0, 1) and not isinstance(to, bool) or to == "host.active":
                continue
            other, _, gives = to.partition(".") if isinstance(to, str) else ("", "", "")
            if other not in by or gives not in by[other].says.get("gives", []):
                can = [f"{x.name}.{g}" for x in blocks for g in x.says.get("gives", [])]
                raise ValueError(f"blocks.{b.name}.{port} must be 0, 1 or one of {', '.join(['host.active', *can])}, got {to!r}")
    return blocks


def _ports(b: Block, verilog: str) -> dict[str, tuple[bool, str]]:
    """{port: (output, its width as Verilog has it, with the block's numbers in it)} of the block's module."""
    m = re.search(rf"\bmodule\s+{b.top}\b(.*?)\)\s*;", verilog, re.S)
    head = re.sub(r"//[^\n]*", "", m[1]) if m else ""
    out = {}
    for way, width, name in re.findall(r"\b(input|output)\s+(?:wire|reg|logic)?\s*(?:signed\s*)?(\[[^\]]+\])?\s*(\w+)", head):
        out[name] = (way == "output", re.sub(r"\b[A-Z][A-Z0-9_]*\b", lambda k: str(b.values.get(k[0], k[0])), width))
    return out


def verilog(top: str, blocks: list[Block]) -> str:
    """The module that joins the blocks."""
    regs, happen = registers(blocks), sources(blocks)
    pins = ["input  wire clk", "input  wire rst_n", *(f"{w:<6} wire {p}" for p, w in HOST_PINS.items())]
    wires, made, taken_names = [], [], {"clk", "rst_n", *HOST_PINS, *INSIDE}
    held = [r for r in regs if r.write]
    for b in blocks:
        ports, joins = _ports(b, "".join(s.read_text(encoding="utf-8") for s in b.sources)), []
        outside = b.says.get("pins", {})
        need = {*outside, *b.joined, *(r["port"] for r in b.says.get("registers", [])), *(r["read"] for r in b.says.get("registers", []) if "read" in r),
                *(e["port"] for e in b.says.get("events", [])), *b.says.get("gives", [])}
        if lost := need - set(ports):
            raise ValueError(f"{b.folder}: its module {b.top} has no port {', '.join(sorted(lost))}")
        for port, (output, width) in ports.items():
            to = f"{b.name}_{port}"
            if port in ("clk", "rst_n"):
                to = port
            elif port in outside:
                to = f"{b.name}_{outside[port]}" if outside[port] else b.name
                if to in taken_names:
                    raise ValueError(f"blocks: a pin would be called {to}, and so is another wire. Give the block {b.name} another name")
                taken_names.add(to)
                pins.append(f"{'output' if output else 'input '} wire {width + ' ' if width else ''}{to}")
            elif port in b.joined:
                j = b.joined[port]
                to = f"1'b{j}" if isinstance(j, int) else "active" if j == "host.active" else j.replace(".", "_")
            elif port == b.says.get("takes_events"):
                to = "{" + ", ".join(w for _, w in reversed(happen)) + "}"
            elif any(r.block == b.name and r.port == port and r.write for r in regs):
                pass                        # a register below
            elif any(r.block == b.name and r.read == port for r in regs):
                r = next(r for r in regs if r.block == b.name and r.read == port)
                seen = "sent[0]" if r.bits == 1 else f"sent[{min(r.bits, 8) - 1}:0] != 0"
                wires.append(f"wire {to} = taken && taken_address == 7'd{r.address} && {seen};")
            elif output:
                wires.append(f"wire {width + ' ' if width else ''}{to};")
            else:
                raise ValueError(f"{b.folder}: port {port} of {b.top} is an input that its `block` says nothing about")
            joins.append(f".{port}({to})")
        values = ", ".join(f".{k}({v})" for k, v in b.values.items())
        made.append(f"    {b.top} {'#(' + values + ') ' if values else ''}i_{b.name} (\n        {', '.join(joins)});")
    reads, writes, resets, shadows = [f"            7'd0: value = 8'd{number_of(regs, happen)};"], [], [], []
    for r in regs:
        whole = f"{r.block}_{r.port}"
        for i in range(r.count):
            for k in range(r.bytes):
                low, high = i * r.bits + 8 * k, i * r.bits + min(8 * k + 8, r.bits) - 1
                part = whole if r.bits * r.count == 1 else f"{whole}[{high}:{low}]" if high > low else f"{whole}[{low}]"
                pad = 8 - (high - low + 1)
                at = r.address + i * r.bytes + k
                reads.append(f"            7'd{at}: value = {f'held[{8 * k - 1}:{8 * k - 8}]' if k else f'{{{pad}' + chr(39) + f'd0, {part}}}' if pad else part};")
                if r.write:
                    writes.append(f"            7'd{at}: {part} <= data{'' if not pad else f'[{high - low}:0]' if high > low else '[0]'};")
        if r.bytes > 1:
            for i in range(r.count):
                low, high = i * r.bits + 8, (i + 1) * r.bits - 1
                shadows.append((r.address + i * r.bytes, f"{whole}[{high}:{low}]", high - low + 1))
        if r.write:
            wires.append(f"reg [{r.bits * r.count - 1}:0] {whole};" if r.bits * r.count > 1 else f"reg {whole};")
            resets.append(f"            {whole} <= " + ("{" + f"{r.count}{{{r.bits}'d{r.reset}}}" + "};" if r.count > 1 else f"{r.bits}'d{r.reset};"))
    text = [MADE, "`default_nettype none", f"module {top} (", ",\n".join(f"    {p}" for p in pins), ");",
            "    wire [6:0] address, taken_address;", "    wire load, taken, write, active;", "    wire [7:0] data, sent;", "    reg  [7:0] value;",
            f"    {HOST} host (.clk(clk), .rst_n(rst_n), .sck(sck), .mosi(mosi), .miso(miso), .cs_n(cs_n), .address(address), .load(load), .value(value),",
            "        .taken(taken), .taken_address(taken_address), .sent(sent), .write(write), .data(data), .active(active));", "",
            *(f"    {w}" for w in wires), "", *made, ""]
    if shadows:
        w = max(s[2] for s in shadows)
        w = 8 * -(-w // 8)
        text += ["    // the higher bytes of a value are held when its lowest is read, so that all are of one moment", f"    reg [{w - 1}:0] held;",
                 "    always @(posedge clk or negedge rst_n)", f"        if (!rst_n) held <= {w}'d0;", "        else if (load) case (address)",
                 *(f"            7'd{at}: held <= {part if n == w else f'{{{w - n}' + chr(39) + f'd0, {part}}}'};" for at, part, n in shadows), "            default: ;", "        endcase", ""]
    text += ["    always @(*)", "        case (address)", *reads, "            default: value = 8'd0;", "        endcase", ""]
    if held:
        text += ["    always @(posedge clk or negedge rst_n)", "        if (!rst_n) begin", *resets, "        end else if (write) case (address)", *writes,
                 "            default: ;", "        endcase", ""]
    else:
        text += ["    wire unused_write = &{1'b0, write, data};"]
    unused = ["load" if not shadows else "", "" if any(r.read for r in regs) else "taken, taken_address, sent", "" if any("host.active" in map(str, b.joined.values()) for b in blocks) else "active"]
    if any(unused):
        text.append(f"    wire unused = &{{1'b0, {', '.join(u for u in unused if u)}}};")
    return "\n".join([*text, "endmodule", "`default_nettype wire", ""])


# ----------------------------------------------------------------------------- what the firmware, the tests and a person need of it
def _c_type(r: Register) -> str:
    return f"{'' if r.signed else 'u'}int{8 if r.bits <= 8 else 16 if r.bits <= 16 else 32}_t"


def header(part: str, regs: list[Register], events: list) -> str:
    """A C header: a function for each register, the events' numbers. The firmware gives one function that moves the bytes."""
    p, big = part.lower(), part.upper()
    out = [f"/* Made by boardman from the chip.json of {big}: its registers for the firmware. */", f"#ifndef {big}_H", f"#define {big}_H", "#include <stdint.h>", "",
           "/* Yours to write: CS low, send n bytes and put what comes back in their place, CS high. SPI mode 0, highest bit first. */",
           f"void {p}_transfer(uint8_t *bytes, int n);", "",
           f"#define {big}_NUMBER 0x{number_of(regs, events):02X}  /* {p}_number() of the chip that this header is for */",
           f"static inline uint8_t {p}_number(void) {{ uint8_t b[2] = {{0x80, 0}}; {p}_transfer(b, 2); return b[1]; }}", ""]
    if events:
        out += [f"enum {p}_event {{ {big}_NOTHING = 0, " + ", ".join(f"{big}_{n.upper()} = {i}" for i, (n, _) in enumerate(events, 1)) + " };", ""]
    for r in regs:
        t, i = _c_type(r), "int i" if r.count > 1 else "void"
        at = f"0x{r.address:02X}" + (f" + {f'{r.bytes} * ' if r.bytes > 1 else ''}i" if r.count > 1 else "")
        value = " | ".join(f"({'u' if r.bits > 8 else ''}int{32 if r.bits > 16 else 16}_t)b[{k + 1}] << {8 * k}" if k else "b[1]" for k in range(r.bytes))
        out.append(f"/* {r.says}{f'. i: which, 0 to {r.count - 1}' if r.count > 1 else ''} */")
        out.append(f"static inline {t} {p}_{r.name}({i}) {{ uint8_t b[{r.bytes + 1}] = {{(uint8_t)(0x80 + {at})}}; {p}_transfer(b, {r.bytes + 1}); return ({t})({value}); }}")
        if r.write:
            values = ", ".join(f"(uint8_t)(v >> {8 * k})" if k else "(uint8_t)v" for k in range(r.bytes))
            out.append(f"static inline void {p}_set_{r.name}({'int i, ' if r.count > 1 else ''}{t} v) {{ uint8_t b[{r.bytes + 1}] = {{(uint8_t)({at}), {values}}}; {p}_transfer(b, {r.bytes + 1}); }}")
    return "\n".join([*out, "#endif", ""])


def _slug(text: str) -> str:
    return "_".join(re.findall(r"[a-z0-9]+", text.lower())[:7])


def stub(number: str, sentence: str) -> str:
    quoted = sentence.replace("\\", "\\\\").replace('"', '\\"')
    return f'\n\ndef test_{number.lower()}_{_slug(sentence)}(chip):\n    """{quoted}"""\n    # not written yet: until it looks at the chip, {number} is not checked\n'


FRAME_TESTS = '''"""{part} against the sentences of its chip.json. Every test gets a chip fresh out of its reset, and its name says which
sentence it is about (test_r1_...). check(own_chip={{"path": ...}}) runs them, and then plants faults in the chip to test the tests.

  chip.set("pin", 1), chip.get("pin"), chip.run(clocks), chip.ms(5)
  chip.read("servo_width", 2), chip.write("servo_width", 200, 2)       a register by its name, and which of several
  chip.events["buttons0_on"]                                           the number that the queue gives for it
"""


def test_the_chip_and_its_registers_wake_up_as_said(chip):
    assert chip.spi([0x80, 0])[1] == chip.number
    for name, r in chip.registers.items():
        if r["write"]:
            for i in range(r["count"]):
                assert chip.read(name, i) == r["reset"], name


def test_registers_keep_what_is_written(chip):
    wrote = {{}}
    for turn in (0x35, 0xCA):
        for name, r in chip.registers.items():
            if r["write"]:
                for i in range(r["count"]):
                    wrote[name, i] = (turn + 7 * len(wrote)) & (1 << r["bits"]) - 1
                    chip.write(name, wrote[name, i], i)
        for (name, i), v in wrote.items():
            assert chip.read(name, i) == v, (name, i)
'''


def readme(part: str, must: dict, blocks: list[Block], regs: list[Register], events: list, hz: int) -> str:
    out = [f"# {part}", "", "What it does:", "", *(f"- **{n}:** {t}" for n, t in must.items()), "", f"Made of {', '.join(f'`{b.name}` ({b.top})' for b in blocks)}, joined by boardman. "
           f"Its clock is {hz / 1e6:g} MHz, so SCK can go up to {hz / 8e6:g} MHz.", "",
           "SPI mode 0, highest bit first. A transfer is 0x80 + address to read or the address to write, then the bytes; the address goes up by one with each.",
           f"`{part.lower()}.h` has a function for each register.", "", "| Address | Register | Bits | | |", "|---|---|---|---|---|",
           f"| 0 | number | 8 | read | {number_of(regs, events)} for this list of registers |"]
    for r in regs:
        last = r.address + r.bytes * r.count - 1
        out.append(f"| {r.address}{f' to {last}' if last > r.address else ''} | {r.name}{f'[0 to {r.count - 1}]' if r.count > 1 else ''} | {r.bits} | "
                   f"{f'read, write; {r.reset} at power-up' if r.write else 'read'} | {r.says}{', lowest byte first' if r.bytes > 1 else ''} |")
    if events:
        out += ["", "| Event | |", "|---|---|", *(f"| {i} | {n} |" for i, (n, _) in enumerate(events, 1))]
    return "\n".join([*out, ""])


def make(folder: Path, part: str, hz: int, asked: dict, must: dict, keep: dict) -> list[str]:
    """Writes the chip's files into folder; returns the names of those written. Its test.py and README.md are only added to, or left as they are.
    keep: what its chip.json had besides. All is made beside it first and compiled, so what can't work leaves the folder as it was."""
    with tempfile.TemporaryDirectory(prefix="boardman-chip-", ignore_cleanup_errors=True) as tmp:
        new = Path(tmp) / folder.name
        new.mkdir()
        for f in (folder / n for n in (f"{part.lower()}.v", "test.py", "README.md")):
            if f.is_file():
                shutil.copy2(f, new / f.name)
        for f in folder.rglob("*.*vh"):             # what a block of one's own includes
            (new / f.relative_to(folder)).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, new / f.relative_to(folder))
        names = _write(new, folder, part, hz, asked, must, keep)
        build(load(new))
        try:
            compile((new / "test.py").read_text(encoding="utf-8-sig"), "test.py", "exec")
        except SyntaxError as e:
            raise ValueError(f"Python can't read {folder / 'test.py'}, line {e.lineno}: {e.msg}. The chip is as it was; mend that line first") from e
        for f in names:
            (folder / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(new / f, folder / f)
    return names


def _write(folder: Path, beside: Path, part: str, hz: int, asked: dict, must: dict, keep: dict) -> list[str]:
    """beside: the chip's folder, from which a block of one's own is looked for."""
    top = part.lower()
    frame = folder / f"{top}.v"
    if frame.is_file() and not frame.read_text(encoding="utf-8").startswith(MADE):
        raise FileExistsError(f"{frame} is not one that boardman made, or its first line is gone: the joined blocks would go there. Move it")
    blocks = plan(asked, hz, beside)
    if top in (inside := {HOST, *(b.top for b in blocks)}):
        raise ValueError(f"part {part.upper()}: a block in it is called {top} too. Give the chip another name than {', '.join(sorted(inside))}")
    regs, events = registers(blocks), sources(blocks)
    text = verilog(top, blocks)         # what is wrong with the blocks shows before a file is written
    files = {f"{FOLDER}/{HOST}.v": HERE / HOST / f"{HOST}.v"}
    for b in blocks:
        for s in b.sources:
            name = f"{FOLDER}/{s.name}"
            if name in files and files[name].read_bytes() != s.read_bytes():
                raise ValueError(f"two blocks have a file {s.name}, and they differ")
            files[name] = s
        for s in b.folder.rglob("*.*vh"):
            files[f"{FOLDER}/{s.relative_to(b.folder).as_posix()}"] = s
    d = {"part": part.upper(), "top": top, "sources": [frame.name, *(f for f in files if Path(f).suffix in (".v", ".sv"))], "clock": {"pin": "clk", "hz": hz}, "reset": {"pin": "rst_n", "active": "low"},
         "spi": {**SPI, "hz": hz // SPI_PART}, **({"must": must} if must else {}), "blocks": asked,
         "registers": {r.name: {"address": r.address, "bits": r.bits, "count": r.count, "write": r.write, "reset": r.reset, "signed": r.signed} for r in regs},
         "number": number_of(regs, events), **({"events": {n: i for i, (n, _) in enumerate(events, 1)}} if events else {}), **keep}
    (folder / FOLDER).mkdir(parents=True, exist_ok=True)
    for name, source in files.items():
        if source.resolve() != (folder / name).resolve():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, folder / name)
    frame.write_text(text, encoding="utf-8")
    (folder / "chip.json").write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    (folder / f"{top}.h").write_text(header(part, regs, events), encoding="utf-8")
    tests = folder / "test.py"
    had = tests.read_text(encoding="utf-8") if tests.is_file() else FRAME_TESTS.format(part=part.upper())
    new = [stub(n, t) for n, t in must.items() if not re.search(rf"^def test_(?:\w*_)?{n.lower()}(?:_|\()", had, re.M)]
    tests.write_text(had.rstrip("\n") + "\n" + "".join(new), encoding="utf-8")
    if not (folder / "README.md").is_file() or (folder / "README.md").read_text(encoding="utf-8").startswith(f"# {part.upper()}\n\nWhat it does:"):
        (folder / "README.md").write_text(readme(part.upper(), must, blocks, regs, events, hz), encoding="utf-8")
    return sorted([frame.name, *files, "chip.json", f"{top}.h", "test.py", "README.md"])


def stale(folder: Path, top: str, hz: int, asked: dict) -> bool:
    """Whether the joined Verilog is of other blocks than the chip.json's now."""
    f = folder / f"{top}.v"
    if not f.is_file() or not (had := f.read_text(encoding="utf-8")).startswith(MADE):
        return False                    # its person took it over
    return had != verilog(top, plan(asked, hz, folder))
