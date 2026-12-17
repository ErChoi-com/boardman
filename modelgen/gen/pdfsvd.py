"""A minimal SVD built from a reference manual's text alone (no vendor SVD): the peripheral address table,
each register's heading, offset and bit fields, and the interrupt vector table.

The text is `pdftotext -layout` of the manual.  Two field layouts are read: ST's prose ("Bit 11 UIFREMAP:",
"Bits 9:8 CKD[1:0]:") and the table form Puya and others use ("12  ABRRQ  W  0  ...").  Registers go to a
peripheral by the register-map section the address table names for it (ST), else by register-name prefix
(USART_CR1 -> USART1, GPIOx_MODER -> GPIOA, TIMx_CR1 -> TIM16 when no exact name claims it).

usage: python -I pdfsvd.py <manual.txt> <device> <cpu> <out.svd> [--absent NAME,NAME...]
cpu: an SVD cpu name (CM0PLUS, CM4); --absent: peripherals the manual covers but this part lacks."""
import re
import sys
from collections import defaultdict
from pathlib import Path
from xml.sax.saxutils import escape

HEX = r"0x[0-9A-Fa-f]{4}\s?[0-9A-Fa-f]{4}"
TABLE_ROW = re.compile(rf"({HEX})\s*-\s*({HEX})(.*)$")
HEADING = re.compile(r"^\s*(\d+(?:\.\d+){1,3})\.?\s+([^.]*?)\(([A-Z][A-Z0-9]*x?[A-Z0-9]*_[A-Z0-9_x]+)\)(.*)$")
OFFSET = re.compile(r"Address offset:\s*(0x[0-9A-Fa-f]+)")
ST_FIELD = re.compile(r"^\s*Bits?\s+(\d+)(?::(\d+))?\s+([A-Z][A-Z0-9_]*y?)(\[\d+(?::\d+)?\])?\s*:")
TABLE_FIELD = re.compile(r"^\s*(\d+)(?::(\d+))?\s+([A-Z][A-Z0-9_]*y?)(\[\d+(?::\d+)?\])?\s+"
                         r"(RW|R|W|RC_W0|RC_W1|RC_R|RS|RES|R/W|RO|WO|W1C|RW1C)\b")
SECTION_REF = re.compile(r"Section\s+(\d+(?:\.\d+)+)")
VECTOR = re.compile(r"^\s*(\d{1,3})\s+(?:-?\d{1,3}\s+)?(?:settable\s+)?([A-Z][A-Z0-9_]+)\s{2,}")
NOT_PERIPHERAL = {"RESERVED", "SRAM", "FLASH MEMORY", "MAIN FLASH", "SYSTEM MEMORY", "OPTION BYTES",
                  "ENGI BYTES", "OTP", "USBRAM", "IOPORT", "AHB", "APB"}


def _hex(s: str) -> int:
    return int(s.replace(" ", ""), 16)


def address_table(lines: list[str]) -> dict:
    """{peripheral: (base, size, section or None)} from the boundary-address table rows."""
    out = {}
    for i, line in enumerate(lines):
        m = TABLE_ROW.search(line)
        if not m:
            continue
        start, end, rest = _hex(m.group(1)), _hex(m.group(2)), m.group(3)
        rest = re.sub(r"\b\d+\s*(?:KB|Kbytes|KBytes|MB|bytes)\b|~", " ", rest, flags=re.I)
        sec = SECTION_REF.search(rest)
        name = rest[: sec.start()] if sec else rest
        name = re.sub(r"\(\d\)|（\s*）|\s\d\s*$", " ", name).strip()
        if not name and i + 1 < len(lines):      # the name sits on the next line in some layouts
            continue
        word = re.match(r"([A-Z][A-Z0-9]*)", name)
        if not word or name.upper() in NOT_PERIPHERAL or name.upper().startswith("RESERVED"):
            continue
        if not 0x40000000 <= start < 0x60000000:  # peripheral space only (Cortex-M); not memories
            continue
        size = end - start + 1 if end > start else 0
        size = max(0x400, -(-size // 0x400) * 0x400) if size < 0x10000 else 0x400   # a typo'd end (0x4001 3800-0x4001 3018)
        out.setdefault(word.group(1), (start, size, sec.group(1) if sec else None))
    return out


ALONE_NAME = re.compile(r"^\s*\(([A-Z][A-Z0-9]*x?[A-Z0-9]*_[A-Z0-9_x]+)\)(.*)$")
NUMBERED = re.compile(r"^\s*\d+(?:\.\d+){1,3}\.?\s+\S")


def _join_wrapped(lines: list[str]) -> list[str]:
    """A heading whose (REG_NAME) wrapped onto the next line, joined back onto one line."""
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        if NUMBERED.match(line) and "(" not in line and i + 1 < len(lines) and ALONE_NAME.match(lines[i + 1]):
            out.append(line.rstrip() + " " + lines[i + 1].strip())
            i += 2
            continue
        out.append(line)
        i += 1
    return out


def registers(lines: list[str]) -> list[dict]:
    """[{name, prefix, section, offset, fields: [(name, lsb, width)]}] from each register heading."""
    regs, cur = [], None
    for line in _join_wrapped(lines):
        h = HEADING.match(line)
        if h and "...." not in line and ". . ." not in line:
            full = h.group(3)
            cur = {"full": full, "prefix": full.split("_")[0], "name": full.split("_", 1)[1],
                   "section": h.group(1), "offset": None, "fields": [], "desc": h.group(2).strip()}
            regs.append(cur)
            continue
        if cur is None:
            continue
        o = OFFSET.search(line)
        if o and cur["offset"] is None:
            cur["offset"] = int(o.group(1), 16)
            continue
        f = ST_FIELD.match(line) or TABLE_FIELD.match(line)
        if f and f.group(3).upper() not in ("RESERVED", "RES"):
            hi, lo = int(f.group(1)), int(f.group(2) if f.group(2) is not None else f.group(1))
            hi, lo = max(hi, lo), min(hi, lo)
            name, br = f.group(3), f.group(4)
            if hi >= 32 or any(n == name for n, _, _ in cur["fields"]):
                continue
            if name.endswith("y"):                # MODEy[1:0] over bits 31:0: one field per pin (MODE0..MODE15)
                w = (lambda a: int(a[0]) - int(a[-1]) + 1)(re.findall(r"\d+", br)) if br else 1
                cur["fields"] += [(f"{name[:-1]}{i}", lo + i * w, w) for i in range((hi - lo + 1) // w)]
            else:
                cur["fields"].append((name, lo, hi - lo + 1))
    return [r for r in regs if r["offset"] is not None]


def _claims(prefix: str, inst: str) -> int:
    """How well a register-name prefix names a peripheral instance: 3 exact, 2 the instance less its
    number (USART for USART1), 1 an x wildcard (GPIOx, TIMx); 0 none."""
    if prefix == inst:
        return 3
    if re.sub(r"\d+$", "", inst) == prefix:
        return 2
    if prefix.endswith("x") and inst.startswith(prefix[:-1]) and inst != prefix[:-1]:
        return 1
    return 0


def vectors(lines: list[str]) -> dict:
    """{interrupt name: line} from the vector table (position, priority, acronym rows)."""
    out = {}
    for line in lines:
        m = VECTOR.match(line)
        if m and "0x0000" in line and int(m.group(1)) < 240:
            out.setdefault(m.group(2), int(m.group(1)))
    return out


def build(text: str, device: str, cpu: str, absent=()) -> tuple[str, dict]:
    lines = text.splitlines()
    table = {k: v for k, v in address_table(lines).items() if k not in set(absent)}
    regs = registers(lines)
    irqs = vectors(lines)
    per = defaultdict(dict)
    for inst, (base, size, sec) in table.items():
        chapter = ".".join(sec.split(".")[:2]) if sec else None
        own = [r for r in regs if chapter and r["section"].startswith(chapter + ".")]
        if not own:
            best = max((_claims(r["prefix"], inst) for r in regs), default=0)
            own = [r for r in regs if best and _claims(r["prefix"], inst) == best]
        for r in own:
            if r["offset"] < size:
                per[inst].setdefault(r["name"], r)
    stats = {"peripherals": len(table), "with_registers": sum(1 for p in per.values() if p),
             "registers": sum(len(p) for p in per.values()), "interrupts": len(irqs)}
    out = ['<?xml version="1.0" encoding="utf-8"?>', "<device>", f"  <name>{escape(device)}</name>",
           "  <cpu>", f"    <name>{escape(cpu)}</name>", "  </cpu>",
           "  <addressUnitBits>8</addressUnitBits>", "  <width>32</width>", "  <peripherals>"]
    for inst, (base, size, _) in sorted(table.items(), key=lambda kv: kv[1][0]):
        rs = per.get(inst, {})
        if not rs:
            continue
        out += ["    <peripheral>", f"      <name>{inst}</name>", f"      <baseAddress>{base:#x}</baseAddress>",
                f"      <addressBlock><offset>0x0</offset><size>{size:#x}</size><usage>registers</usage></addressBlock>"]
        for name, line in sorted(irqs.items(), key=lambda kv: kv[1]):
            if any(_claims(t, inst) >= 2 or t == inst for t in name.split("_")):
                out += ["      <interrupt>", f"        <name>{name}</name>", f"        <value>{line}</value>",
                        "      </interrupt>"]
        out.append("      <registers>")
        for r in sorted(rs.values(), key=lambda r: r["offset"]):
            out += ["        <register>", f"          <name>{escape(r['name'])}</name>",
                    f"          <description>{escape(r['desc'])}</description>",
                    f"          <addressOffset>{r['offset']:#x}</addressOffset>", "          <size>32</size>"]
            if r["fields"]:
                out.append("          <fields>")
                for fn, lo, w in sorted(r["fields"], key=lambda f: f[1]):
                    out.append(f"            <field><name>{escape(fn)}</name><bitOffset>{lo}</bitOffset>"
                               f"<bitWidth>{w}</bitWidth></field>")
                out.append("          </fields>")
            out.append("        </register>")
        out += ["      </registers>", "    </peripheral>"]
    out += ["  </peripherals>", "</device>", ""]
    return "\n".join(out), stats


def main(argv):
    absent = []
    if "--absent" in argv:
        i = argv.index("--absent")
        absent = [a.strip() for a in argv[i + 1].split(",") if a.strip()]
        argv = argv[:i] + argv[i + 2:]
    txt, device, cpu, out = argv[1:5]
    svd, stats = build(Path(txt).read_text(encoding="utf-8", errors="replace"), device, cpu, absent)
    Path(out).write_text(svd, encoding="utf-8")
    print(stats)


if __name__ == "__main__":
    main(sys.argv)
