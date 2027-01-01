"""Readers for Renode platform files (.repl) and CMSIS SVD register maps, plus the SVD -> Renode
chip-model generator: each SVD peripheral is matched to the most similar known peripheral (same
register layout = same hardware block) among chips Renode already models, which gives its Renode
type, name pattern, constructor properties and interrupt wiring."""
from __future__ import annotations

import gzip
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

MIN_SIMILARITY = 0.5          # register-name Jaccard below this: no known block matches
CORE_PRIVATE = 0xE0000000     # NVIC, SysTick, SCB, debug: written with the core, not from the SVD
MULTILINE = "'''"             # repl multi-line string delimiter (Python peripheral scripts)
CORE_BLOCKS = ("nvic", "cpu") # names the core part of every generated model provides
MIN_VENDOR_PREFIX = 3         # a library class is the chip's own when its vendor token shares this much with the device
MIN_CLASS_SIMILARITY = 0.1    # a library class whose examples share this much with a block is its kind of block
MIN_LAYOUT_SIMILARITY = 0.5   # (register, offset) Jaccard at which another family's class is taken as the same IP
MIN_ABBREVIATION_GAP = 2      # an abbreviation drops at least this many letters (WDT ~ WATCHDOG, not RTC ~ RSTC)
CATCH_ALL = ("Miscellaneous",)  # Renode namespaces of every kind of block: being in one says nothing of a kind
BY_ORDER = " by order"         # marks a line carried over by position, not by any name or table
SIGNAL_SET = "+"              # key of the vendor signals sharing a line, for an output list learned from them


# ----------------------------------------------------------------------------- .repl
def _num(s: str) -> int:
    """repl numbers: 0x40, 040 (decimal; Renode reads a leading zero as decimal), 64, 0x4000_1400 (int reads
    '_' between digits, the only place NUM and Renode allow one)."""
    return int(s, 16) if s.lower().startswith("0x") else int(s, 10)


NUM = r"0x[0-9A-Fa-f](?:_?[0-9A-Fa-f])*|\d(?:_?\d)*"     # a repl number: one '_' between digits (Renode rejects 0x4__0, 0x40_)


def _bus_addresses(at: str) -> list[tuple[int, int | None]]:
    """Every (address, size) at which a registration puts the block on sysbus:
    'sysbus 0x40000000', 'sysbus <0x40000000, +0x400>', '{ sysbus 0x4..; sysbus 0x5.. }',
    'sysbus new Bus.BusPointRegistration { address: 0x4..; cpu: cpu0 }'."""
    out = []
    for m in re.finditer(rf"sysbus\s+(?:<\s*({NUM})\s*,\s*\+?\s*({NUM})\s*>|({NUM})(?![\w.])|new\s+[\w.]+\s*\{{([^}}]*)\}})", at):
        if m.group(1):
            out.append((_num(m.group(1)), _num(m.group(2))))
        elif m.group(3):
            out.append((_num(m.group(3)), None))
        else:
            a = re.search(rf"address\s*:\s*({NUM})", m.group(4))
            if a:
                out.append((_num(a.group(1)), None))
    return out


def resolve_using(target: str, including: Path, renode_root: Path) -> Path:
    """Where a 'using' line points: './x' and '../x' from the including file, else from the Renode folder."""
    return (including.parent / target) if target.startswith(".") else (renode_root / target)


def _expand(spec: str) -> list[int]:
    """'0-3, 5' -> [0, 1, 2, 3, 5]; bounds may be hex: '0x0C0-0x0C3'."""
    out = []
    for part in spec.split(","):
        lo, _, hi = part.strip().partition("-")
        out += list(range(_num(lo.strip()), _num((hi or lo).strip()) + 1))
    return out


COMBINER = "Miscellaneous.CombinedInput"   # ORs several sources onto one input: the NVIC line behind it is theirs


def read_repl(path: Path, seen=None) -> dict:
    """{name: {"type", "addr", "size", "props": {k: v}, "irqs": {conn: [nvic lines]}, "lines": [...]}}
    for peripherals on sysbus; 'using' files are followed (later entries update earlier ones).
    A source wired to a CombinedInput that drives an NVIC line counts that line among its irqs (and keeps
    the link)."""
    top = seen is None
    out = _read_repl(path, seen)
    if top:
        for e in out.values():
            for conn, tgt, idx in e.get("links", []):
                c = out.get(tgt)
                lines = c and c.get("type") == COMBINER and [v for vs in c["irqs"].values() for v in vs]
                if lines and len(lines) == 1:
                    e["irqs"].setdefault(conn, []).extend(lines * len(idx))
    return out


def _read_repl(path: Path, seen=None) -> dict:
    seen = seen or set()
    path = Path(path)
    if path in seen or not path.exists():
        return {}
    seen.add(path)
    root = path
    while root.name != "platforms" and root.parent != root:
        root = root.parent
    out: dict = {}
    cur = string = brace = None                         # string: (block, property) of an open multi-line string

    def _register(e, at):
        where = _bus_addresses(at)
        if where:
            e["addr"], e["size"] = where[0]
            if len(where) > 1:
                e["addrs"] = [a for a, _ in where]
        elif at.strip() != "sysbus":
            e["at"] = at.strip()
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if string:                                      # a multi-line value (a Python script) is kept verbatim
            string[0]["props"][string[1]] += "\n" + raw
            if raw.count(MULTILINE) % 2:
                string = None
            continue
        line = raw.split("//")[0].rstrip()
        if not line.strip():
            continue
        if brace is not None:                            # inside a multi-line '@ { ... }' registration
            brace[1] += " " + line.strip()
            if brace[1].count("{") <= brace[1].count("}"):
                _register(brace[0], brace[1])
                brace = None
            continue
        m = re.match(r'^using\s+"([^"]+)"', line)
        if m:
            inc = resolve_using(m.group(1), path, root.parent)
            for k, v in _read_repl(inc, seen).items():
                out[k] = v
            continue
        if not line[0].isspace():
            m = re.match(r"^(\w+)\s*:\s*([\w.]+)?\s*(?:@\s*(.*))?$", line)
            if not m:
                cur = None
                continue
            name, typ, at = m.groups()
            e = out.setdefault(name, {"type": None, "addr": None, "size": None, "props": {}, "irqs": {}, "lines": []})
            if typ:
                e["type"] = typ
            if at:
                if at.count("{") > at.count("}"):
                    brace = [e, at]
                else:
                    _register(e, at)
            cur = e
            continue
        if cur is None:
            continue
        s = line.strip()
        cur["lines"].append(s)
        m = re.match(r"^(\w*)\s*->\s*(.*)$", s) or re.match(r"^(\[[^\]]*\])\s*->\s*(.*)$", s)
        if m:
            conn = m.group(1) or ""                     # "" = the block's default (single) interrupt
            nv = []
            for t in m.group(2).split("|"):
                mm = re.match(rf"(\w+(?:#\d+)?)@(?:({NUM})|\[([\dA-Fa-fx_\-, ]+)\])$", t.strip())
                if not mm:
                    continue
                idx = [_num(mm.group(2))] if mm.group(2) else _expand(mm.group(3))
                if mm.group(1) == "nvic":
                    nv += idx
                else:                                   # wired to another block: gpioPortA [0-15] -> exti@[0-15],
                    cur.setdefault("links", []).append((conn, mm.group(1), idx))   # or to one of its inputs: syscfg#0
            if nv:
                cur["irqs"].setdefault(conn, []).extend(nv)
            continue
        m = re.match(r"^(\w+)\s*:\s*(.+)$", s)
        if m:
            cur["props"][m.group(1)] = m.group(2).strip()
            if m.group(2).count(MULTILINE) % 2:
                string = (cur, m.group(1))
    return out


# ----------------------------------------------------------------------------- SVD
def _int(s: str) -> int:
    """SVD numbers: 0x1F, 037 (decimal with a leading zero), #101 (binary), 1_000."""
    s = s.strip().replace("_", "")
    if s.startswith("#"):
        return int(s[1:], 2)
    if s.lower().startswith(("0x", "0b")):
        return int(s, 0)
    return int(s, 10)


def _t(el, tag, default=None):
    x = el.find(tag)
    return x.text.strip() if x is not None and x.text else default


def _unprefixed(reg: str, periph: str, group=None) -> str:
    """A register name less the block's own name in front (ADC_CR -> CR, TIM#_CR# -> CR#): vendors' SVDs write it
    both ways (ST's own C0 SVD has ADC_CR, a manual's register heading CR), and the names should match the same."""
    head, sep, rest = reg.partition("_")
    p = re.sub(r"\d+", "#", (periph or "").upper())
    own = {p, re.sub(r"#$", "", p), re.sub(r"\d+", "#", (group or "").upper())} - {""}
    return rest if sep and rest and not rest.startswith(".") and head in own else reg


def read_svd(path: Path) -> dict:
    """{"name", "vendor": [vendor, vendorID as given], "cpu": {name, fpu, nvicPrioBits},
    "peripherals": {NAME: {base, size, group, regs, irqs: {name: n}}}}."""
    path = Path(path)
    data = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
    root = ET.fromstring(data)
    for el in root.iter():                       # drop namespaces
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    cpu = root.find("cpu")
    cpu_d = {"name": _t(cpu, "name") if cpu is not None else None,
             "fpu": (_t(cpu, "fpuPresent", "false") or "false").lower() in ("true", "1") if cpu is not None else False,
             "prio": _int(_t(cpu, "nvicPrioBits", "0") or "0") if cpu is not None else 0}
    raw = {}
    for p in root.iter("peripheral"):
        raw[_t(p, "name")] = p

    def regs_of(p, depth=0):
        """Register names and REGISTER.FIELD names: fields tell blocks apart where names like CR/SR do not."""
        names = []
        for r in p.iter("register"):
            rn = _t(r, "name")
            if not rn:
                continue
            names.append(rn)
            names += [f"{rn}.{_t(f, 'name')}" for f in r.iter("field") if _t(f, "name")]
        if not names and p.get("derivedFrom") and depth < 5 and p.get("derivedFrom") in raw:
            return regs_of(raw[p.get("derivedFrom")], depth + 1)
        return names

    def field(p, tag, depth=0):
        v = _t(p, tag)
        if v is None and p.get("derivedFrom") in raw and depth < 5:
            return field(raw[p.get("derivedFrom")], tag, depth + 1)
        return v

    def size_of(p, depth=0):
        ab = p.find("addressBlock")
        if ab is not None and _t(ab, "size"):
            return _int(_t(ab, "size"))
        if p.get("derivedFrom") in raw and depth < 5:
            return size_of(raw[p.get("derivedFrom")], depth + 1)
        return None

    def own(p, depth=0):
        """The element holding the registers: the peripheral, or the one it is derived from."""
        if p.find("registers") is None and p.get("derivedFrom") in raw and depth < 5:
            return own(raw[p.get("derivedFrom")], depth + 1)
        return p

    def span(el):
        """(first, end) offsets of the registers and clusters directly under el (cluster contents are relative)."""
        offs = []
        for r in el:
            if r.tag not in ("register", "cluster") or _t(r, "addressOffset") is None:
                continue
            o, dim = _int(_t(r, "addressOffset")), _int(_t(r, "dim", "1") or "1")
            step = _int(_t(r, "dimIncrement", "0") or "0")
            inner = span(r)[1] if r.tag == "cluster" and span(r) else (_int(_t(r, "size", "32") or "32") + 7) // 8
            offs += [o, o + (dim - 1) * step + inner]
        return (min(offs), max(offs)) if offs else None

    def window(p):
        """(first, end) register offsets: where the registers really are inside the address block."""
        regs = own(p).find("registers")
        return span(regs) if regs is not None else None

    def layout(p):
        """(register, offset) pairs: same-named registers at other offsets are another IP (L0 vs L1 RCC).
        A block-name prefix some SVDs put on every register is dropped (I2C_CR1 is CR1)."""
        norm = lambda x: re.sub(r"\d+", "#", (x or "").upper())
        prefixes = tuple(norm(x) + "_" for x in (_t(p, "name"), field(p, "groupName")) if x)
        out = set()
        for r in own(p).iter("register"):
            if _t(r, "name") and _t(r, "addressOffset"):
                n = norm(_t(r, "name"))
                n = next((n[len(x):] for x in prefixes if n.startswith(x)), n)
                out.add((n, _int(_t(r, "addressOffset"))))
        return frozenset(out)

    def bits_of(r):
        """(first bit, width) of a register's fields."""
        for f in r.iter("field"):
            lo = w = None
            if _t(f, "bitOffset") is not None:
                lo, w = _int(_t(f, "bitOffset")), _int(_t(f, "bitWidth", "1") or "1")
            elif _t(f, "lsb") is not None:
                lo = _int(_t(f, "lsb"))
                w = _int(_t(f, "msb", str(lo)) or str(lo)) - lo + 1
            elif _t(f, "bitRange"):
                m = re.match(r"\[(\d+):(\d+)\]", _t(f, "bitRange"))
                if m:
                    lo, w = int(m.group(2)), int(m.group(1)) - int(m.group(2)) + 1
            if lo is not None:
                yield lo, w

    def named(p):
        """{register name: {"offset", "reset", "bits"}}: what offsets alone lose where an SVD puts two registers
        at one offset (G071's EMR1 at IMR1's 0x80)."""
        dflt = _t(p, "resetValue")
        out = {}
        for r in own(p).iter("register"):
            if _t(r, "name") and _t(r, "addressOffset") is not None:
                v = _t(r, "resetValue") or dflt
                out[_t(r, "name").upper()] = {"offset": _int(_t(r, "addressOffset")),
                                              "reset": None if v is None else _int(v),
                                              "bits": sum(((1 << w) - 1) << lo for lo, w in bits_of(r))}
        return out

    def shape(p):
        """(offset, first bit, width) of every field, and (offset, 0, size) of a register with none: the
        layout with the names taken away. A block whose vendor renamed another's registers (WCH's CTLR1 for
        ST's CR1, GigaDevice's CTL0) keeps this."""
        out = set()
        for r in own(p).iter("register"):
            if _t(r, "addressOffset") is None:
                continue
            o, fs = _int(_t(r, "addressOffset")), 0
            for lo, w in bits_of(r):
                out.add((o, lo, w))
                fs += 1
            if not fs:
                out.add((o, 0, _int(_t(r, "size", "32") or "32")))
        return frozenset(out)

    def arrays(p):
        """Register array name -> element count: TIMER EVENTS_COMPARE[%s] -> 6."""
        return {re.sub(r"\[%s\]|%s", "", _t(r, "name")).upper(): _int(_t(r, "dim"))
                for r in own(p).iter() if r.tag in ("register", "cluster") and _t(r, "dim") and _t(r, "name")}

    def reset_at(p):
        """{register offset: reset value} where the SVD states one (the register's, else the block's)."""
        dflt = _t(p, "resetValue")
        out = {}
        for r in own(p).iter("register"):
            v = _t(r, "resetValue") or dflt
            if _t(r, "addressOffset") is not None and v is not None:
                out[_int(_t(r, "addressOffset"))] = _int(v)
        return out

    def select_values(p):
        """The values the SVD lists for the first port-select field (EXTICR1's EXTI0), or None."""
        for r in own(p).iter("register"):
            if re.sub(r"\d+", "#", (_t(r, "name") or "").upper()).endswith("EXTICR#"):
                f = r.find("fields/field")
                vals = [_int(_t(e, "value")) for e in (f.iter("enumeratedValue") if f is not None else ())
                        if _t(e, "value") is not None]
                return sorted(vals) or None
        return None

    out = {}
    for name, p in raw.items():
        base = _t(p, "baseAddress")
        if base is None:
            continue
        regs = [_unprefixed(re.sub(r"\d+", "#", r.upper()), name, field(p, "groupName")) for r in regs_of(p)]
        out[name] = {"base": _int(base), "size": size_of(p), "group": field(p, "groupName"), "desc": field(p, "description"),
                     "regs": frozenset(regs), "irqs": {_t(i, "name"): _int(_t(i, "value")) for i in p.iter("interrupt")},
                     "alt": _t(p, "alternatePeripheral"), "window": window(p), "arrays": arrays(p),
                     "layout": layout(p), "shape": shape(p), "select_values": select_values(p),
                     "reset_at": reset_at(p), "named": named(p)}
    return {"name": _t(root, "name"), "vendor": [v for v in (_t(root, "vendor"), _t(root, "vendorID")) if v],
            "cpu": cpu_d, "peripherals": out}


def _numbers(parts) -> list[int]:
    """Numbers a name lists: two are a range either way (EXTI9_5 -> 5..9, Channel2_3 -> 2, 3), more a list
    (Channel4_5_6_7)."""
    nums = [int(x) for x in parts]
    if len(nums) == 2:
        return list(range(min(nums), max(nums) + 1))
    return nums


def irq_owners(iname: str, names, busy=frozenset()) -> list[tuple[str, str]]:
    """The peripherals an interrupt's name says it serves, each with the part of the name about it:
    TIM1_BRK_TIM9 -> (TIM1, TIM1_BRK), (TIM9, TIM9); USART3_4 -> USART3 and USART4; USART3_8 -> USART3..8;
    DMA1_Channel4_7_DMAMUX_DMA2_Channel1_5 -> DMA1, DMAMUX and DMA2, each with its channels;
    EXTI4_15 -> (EXTI, EXTI4_15).  A token is a peripheral when the SVD has a peripheral of that name
    (names: upper-case); a token that is a peripheral's name plus a number (EXTI4) is that peripheral's.
    Numbers right after a peripheral's own token are other instances when the SVD has them and they are not
    busy (busy: peripherals with lines of their own, so PWM1_2 is PWM1's submodule 2, not PWM2).
    [] when no token names a peripheral."""
    toks = iname.split("_")
    segs, i = [], 0
    while i < len(toks):
        t, u = toks[i], toks[i].upper()
        if u in names:
            segs.append([u, [t]])
            st, ix = _stem(u)
            j = i + 1
            while j < len(toks) and toks[j].isdigit():
                j += 1
            run = toks[i + 1:j]
            if ix.isdigit() and run:
                sib = [x for x in (st + str(n) for n in _numbers([ix] + run)) if x != u]
                if sib and all(x in names and x not in busy for x in sib):
                    segs += [[x, [x]] for x in sib if x != u]
                    i = j
                    continue
            i += 1
            continue
        m = re.fullmatch(r"([A-Z][A-Z0-9]*?[A-Z])(\d+)", u)
        if m and m.group(1) in names and not segs:
            segs.append([m.group(1), [t]])
        elif segs:
            segs[-1][1].append(t)
        i += 1
    out = []
    for owner, parts in segs:
        if all(o != owner for o, _ in out):
            out.append((owner, "_".join(parts)))
    return out


def _own_interrupts(peripherals: dict) -> None:
    """Where an interrupt's name names peripherals that declare no lines at all, give them the line: the SVD
    declares a shared line under one peripheral (TIM1_BRK_TIM9 under TIM1; TIM9 declares none).  Only the
    name says so, so each such line is recorded in the peripheral's "irq_guess".  A line stays on the
    peripheral the SVD declares it under; a holder the name names keeps it under its own part of the name
    (TIM1_BRK).  A peripheral with lines of its own gets none from a name: the SVD has stated its lines
    (SAM's TC1 declares TC3-TC5, so TC1 among TC0's channels is a channel; i.MX RT's PWM2 declares PWM2_0..,
    so PWM1_2 is PWM1's submodule)."""
    names = {n.upper(): n for n in peripherals}
    declares = {n.upper() for n, p in peripherals.items() if p["irqs"]}
    adds = []
    for pn, p in peripherals.items():
        for iname, v in list(p["irqs"].items()):
            for o, part in irq_owners(iname, names, declares):
                if names[o] == pn:
                    if part != iname and part not in p["irqs"]:
                        p["irqs"][part] = p["irqs"].pop(iname)
                elif o not in declares:
                    adds.append((names[o], part, v))
    for n, part, v in adds:
        p = peripherals[n]
        if v not in p["irqs"].values():
            p["irqs"].setdefault(part, v)
            p.setdefault("irq_guess", {})[part] = v


# ----------------------------------------------------------------------------- learning
def _stem(name: str) -> tuple[str, str]:
    """('USART', '1'), ('GPIO', 'A'), ('TIM', '2'), ('I2C', '1'), ('UARTE', '0')."""
    m = re.fullmatch(r"(GPIO|PORT|PIO|P)([A-K])", name.upper())
    if m:
        return m.group(1), m.group(2)
    m = re.fullmatch(r"(.*?[A-Z_])(\d+)", name.upper())
    if m:
        return m.group(1).rstrip("_"), m.group(2)
    return name.upper(), ""


VENDOR_TABLES = "MODELGEN_VENDOR_TABLES"   # =0: generate from the SVD alone (to score against the tables)


def vendor_tables() -> bool:
    """The generator reads the vendors' own interrupt tables (stdata: ST's) when they are there and not
    switched off."""
    if os.environ.get(VENDOR_TABLES, "1") == "0":
        return False
    import stdata
    return stdata.ROOT.is_dir()


def chip_svd(path) -> dict:
    """read_svd, then the chip's interrupts from data that states who owns each line: its vendor's own
    tables where there are any (stdata: ST's, per peripheral and signal), else the SVD's declarations;
    then, for peripherals nothing gives a line, the lines their names are in (_own_interrupts, marked as
    guesses).  read_svd stays the SVD as written (validate.py grades files by it)."""
    S = read_svd(path)
    if vendor_tables():
        import stdata
        stdata.apply(S)
    _own_interrupts(S["peripherals"])
    return S


# a Renode class written for one register layout of a block that ST gave a new one later: (a register that only the new layout has, what
# that means). Names from ST's reference manuals, the classes' layouts from Renode's sources
OLD_LAYOUT = {"I2C.STM32F1_I2C": ("TIMINGR", "no part on the bus answers"), "UART.STM32_UART": ("ICR", "nothing is sent or received"),
              "SPI.STM32SPI": ("TXDR", "nothing is sent or received")}


def other_layout(cls, regs) -> bool:
    """Whether a block with these registers can't be one of this class."""
    return cls in OLD_LAYOUT and OLD_LAYOUT[cls][0] in regs


def learn(pairs) -> list[dict]:
    """Known peripherals from (repl path, svd path) pairs, matched by base address. One whose class has another register layout
    than the chip teaches nothing: Renode's STM32L552 file gives its I2C the F1's class."""
    known = []
    for repl, svd in pairs:
        R, S = read_repl(repl), chip_svd(svd)
        by_addr = {}
        for n, p in S["peripherals"].items():
            by_addr.setdefault(p["base"], []).append((n, p))
        for rn, e in R.items():
            if e.get("addr") is None or e.get("type") is None or e["addr"] not in by_addr:
                continue
            sn, sp = _svd_twin(by_addr[e["addr"]], rn)
            if other_layout(e["type"], sp["regs"]):
                continue
            stem, idx = _stem(sn)
            prefix = rn[: len(rn) - len(idx)] if idx and rn.upper().endswith(idx) else None
            conns, ranges = {}, {}
            for conn, nv in e["irqs"].items():
                if conn.startswith("["):                   # [0-3] -> nvic@[5, 5, 6, 6]: one target per source
                    ranges[conn] = [(v, next((k for k, x in sp["irqs"].items() if x == v), None)) for v in nv]
                    continue
            on = {}                                        # line -> the plain outputs driving it
            for conn, nv in e["irqs"].items():
                if not conn.startswith("["):
                    for v in nv:
                        on.setdefault(v, []).append(conn)
            for v, outs in on.items():                     # several on one line (F103 TIM8 Trigger and Commutation
                conn = outs[0] if len(outs) == 1 else f"[{', '.join(outs)}]"   # on 45): the role wires them all
                iname = next((k for k, x in sp["irqs"].items() if x == v), None)
                if iname:
                    conns[_irq_role(iname, sn)] = conn
                sigs = sorted(x for x, sv in (sp.get("signals") or {}).items() if sv == v)
                if len(outs) == 1 and conn not in ("", "IRQ"):   # a class's default output names no signal
                    for sig in sigs:
                        conns.setdefault(sig, conn)        # the vendor's signal on that line: EV, ER
                elif sigs:                                 # a list is known only for the whole set of signals
                    conns.setdefault(SIGNAL_SET.join(sigs), conn)   # on the line (BRK+COM+TRG+UP)
            known.append({"chip": Path(repl).stem, "repl_path": str(repl), "svd_path": str(svd), "svd_name": sn, "stem": stem, "regs": sp["regs"], "type": e["type"],
                          "layout": sp["layout"], "shape": sp.get("shape", frozenset()),
                          "prefix": prefix, "renode_name": rn, "props": e["props"], "conns": conns, "ranges": ranges,
                          "refprops": sorted(k for k, v in e["props"].items() if v in R),
                          "reftypes": {k: R[v]["type"] for k, v in e["props"].items() if v in R and R[v].get("type")},
                          "refaddrs": {k: R[v]["addr"] for k, v in e["props"].items()
                                       if v in R and R[v].get("addr") is not None},
                          "shadowed": {a - e["addr"] for o, x in R.items() if o != rn
                                       for a in (x.get("addrs") or [x.get("addr")])
                                       if a is not None and e["addr"] < a < e["addr"] + (sp["size"] or 0)},
                          "receives": any(tn == rn for x in R.values() for _, tn, _ in x.get("links", [])),
                          "port_inputs": any(tn.startswith(rn + "#") for x in R.values() for _, tn, _ in x.get("links", [])),
                          "links": [(c, _stem(_svd_twin(by_addr[R[tb]["addr"]], tb)[0])[0], idx)   # syscfg#0: syscfg's
                                    for c, tn, idx in e.get("links", []) for tb in [tn.partition("#")[0]]
                                    if tb in R and R[tb].get("addr") in by_addr],
                          "deps": {v: {"rel": R[v]["addr"] - e["addr"], "type": R[v]["type"], "size": R[v]["size"],
                                       "props": R[v]["props"]}
                                   for v in e["props"].values() if v in R and (R[v].get("type") or "").startswith("Memory.")
                                   and R[v].get("addr") is not None},
                          "lines": [l for l in e["lines"] if "->" not in l and ":" in l]})
    return known


def _svd_twin(cands, renode_name):
    """Of the SVD peripherals sharing a base (SPI0/TWIM0/TWI0 on one address), the one the Renode
    block is named after; else the shortest name."""
    rn = _alnum(renode_name)
    return max(cands, key=lambda t: (_prefix(_alnum(t[0]), rn), -len(t[0])))


def _irq_role(iname: str, pname: str) -> str:
    """The part of an interrupt's name that says what it is, not which instance: I2C1_EV -> EV."""
    s = iname.upper()
    for k in (pname.upper(), _stem(pname)[0] + _stem(pname)[1]):
        s = s.replace(k, "")
    s = re.sub(r"\d+", "", s).strip("_")
    return s or "IRQ"


def _owner(iname: str, pname: str) -> str:
    """The peripheral an example's interrupt name was learned under (DMA1 of DMA1_Stream3): its leading
    word and number, so DMA1_Stream3 learned on DMA1 is keyed like DMA2_Stream3 on DMA2."""
    m = re.match(r"[A-Za-z]+\d*", iname)
    return m.group(0) if m else pname


def _irq_key(iname: str, pname: str) -> str:
    """The interrupt's name without the block's own name, numbers kept: DMA1_Stream3 on DMA1 -> STREAM3."""
    s = iname.upper()
    for k in (pname.upper(), _stem(pname)[0] + _stem(pname)[1]):
        if s.startswith(k):
            s = s[len(k):]
            break
    return s.strip("_") or "IRQ"


def _jaccard(a, b) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


PROBE: dict = {}   # class_probe.json's "chips" (classprobe.py: what Renode logs as unhandled), set by the caller
_MEASURED: dict = {}


def measured(known) -> tuple[dict, dict]:
    """({class: offsets shown unmodelled}, {class: offsets shown read}): an offset is unmodelled when an example
    chip's block logged it unhandled and none read it cleanly. Only the chips in known count, so a leave-one-out
    run does not see its left-out chip. 'Read cleanly' is all a read probe shows: a register that drops writes
    (STM32WBA_EXTI's IMR1) still counts as read."""
    chips = frozenset(k["chip"] for k in known)
    key = (id(PROBE), chips)
    if key not in _MEASURED:
        bad, good = {}, {}
        for c in chips:
            for b in PROBE.get(c, {}).values() if isinstance(PROBE.get(c), dict) and "error" not in PROBE[c] else ():
                u = set(b["unhandled"])
                bad.setdefault(b["type"], set()).update(u)
                good.setdefault(b["type"], set()).update(set(b["probed"]) - u)
        _MEASURED[key] = ({t: frozenset(v - good.get(t, set())) for t, v in bad.items()},
                          {t: frozenset(v) for t, v in good.items()})
    return _MEASURED[key]


def unmodelled(known) -> dict:
    return measured(known)[0]


def _fields_at(shape) -> dict:
    """{offset: the (bit, width) of its fields}."""
    out: dict = {}
    for o, *field in shape:
        out.setdefault(o, set()).add(tuple(field))
    return out


def nearest(known, stem, regs, name=None, shape=()):
    """Most similar known block; among equals the same instance (AGT1 for AGT1: its own wiring). When that
    block's class is shown (PROBE) to leave some of this block's register offsets unhandled, an example
    similar enough whose class has fewer shown gaps there and more offsets shown read than shown missing
    (net) than the match takes its place, the highest net first: Renode's G0 file gives its EXTI a class
    without the G0's EXTICR and IMR. Unmeasured offsets count for no class, so a class probed nowhere near
    this block (net 0) cannot look cleaner than one shown to read most of it and miss one. An example's offset
    counts as read only where its register has most of its fields in the same places as this block's: the H7's
    ADC answers at offsets of an L4's with other registers."""
    best, key = None, (0.0, False)
    scored = []
    for k in known:
        if k["type"].startswith("Memory."):      # a shipped file's placeholder memory models no registers
            continue
        s = _jaccard(regs, k["regs"]) + (0.01 if k["stem"] == stem else 0.0)
        scored.append((s, k))
        kk = (s, k["svd_name"] == name)
        if kk > key:
            best, key = k, kk
    score = key[0]
    if best is None or score < MIN_SIMILARITY:
        return None, score
    if mine := _fields_at(shape):
        gaps, good = measured(known)

        def miss(t):
            return len(gaps.get(t, frozenset()) & mine.keys())

        def net(k):
            its = _fields_at(k.get("shape", ()))
            return sum(not its or _jaccard(mine[o], its.get(o, set())) >= SAME_REGISTER for o in good.get(k["type"], frozenset()) & mine.keys()) - miss(k["type"])
        if miss(best["type"]):
            alt = [(n, s, k["svd_name"] == name, k) for s, k in scored
                   if s >= MIN_SIMILARITY and miss(k["type"]) < miss(best["type"]) and (n := net(k)) > net(best)]
            if alt:
                _, s, _, k = max(alt, key=lambda t: t[:3])
                return k, s
    return best, score


SAME_REGISTER = 0.5          # (bit, width) Jaccard at which two registers at one offset are taken for the same
MIN_SHAPE_SIMILARITY = 0.7   # (offset, bit, width) Jaccard at which a block with other register names is the same IP
MIN_SHAPE_CONTAINED = 0.95   # or: this much of the block's layout is in the example's (a smaller part: 8 GPIO pins of 16)
MIN_SHAPE_CONTAINED_JACCARD = 0.45   # ... with this much overlap left, and a name of the same kind
MIN_SHAPE_FIELDS = 12        # fewer fields than this say too little to tell IPs apart by layout alone


def _same_kind(stem, other):
    """Two SVD block stems name one kind of block: TIMER/TIM, GPIO/GPIO, USART/UART (not PSM/EXTI)."""
    a, b = _alnum(stem), _alnum(other)
    return _prefix(a, b) >= MIN_VENDOR_PREFIX or _abbreviates(a, b) or _abbreviates(b, a) or (a and a in b) or (b and b in a)


def nearest_by_shape(known, shape, stem=""):
    """Most similar known block by layout alone, for a block whose register names match none (a vendor's
    clone of another's IP under its own names: WCH's CTLR1 for ST's CR1). Taken when the layouts are alike
    (MIN_SHAPE_SIMILARITY), or when the block's layout lies inside the example's and the names are of one
    kind (a GPIO port with half the pins). Single-bit fields make many blocks look alike (a power-state
    register and an EXTI), hence the kind check. Returns (None, score) when nothing is taken."""
    if len(shape) < MIN_SHAPE_FIELDS:
        return None, 0.0
    best, key = None, (False, 0.0)
    for k in known:
        if k["type"].startswith("Memory."):
            continue
        ks = k.get("shape", ())
        if len(ks) < MIN_SHAPE_FIELDS:
            continue
        j, c = _jaccard(shape, ks), len(shape & ks) / len(shape)
        ok = j >= MIN_SHAPE_SIMILARITY or (c >= MIN_SHAPE_CONTAINED and j >= MIN_SHAPE_CONTAINED_JACCARD
                                           and _same_kind(stem, k["stem"]))
        if (ok, j + c) > key:
            best, key = k, (ok, j + c)
    return (best, key[1] / 2) if key[0] else (None, key[1] / 2)


# ----------------------------------------------------------------------------- generating
CORES = {"CM0": "cortex-m0", "CM0PLUS": "cortex-m0+", "CM0+": "cortex-m0+", "CM1": "cortex-m1", "CM3": "cortex-m3",
         "CM4": "cortex-m4", "CM7": "cortex-m7", "CM23": "cortex-m23", "CM33": "cortex-m33", "CM35P": "cortex-m35p",
         "CM52": "cortex-m52", "CM55": "cortex-m55", "CM85": "cortex-m85",
         "SC000": "cortex-m0", "SC300": "cortex-m3"}          # CMSIS <cpu><name> -> Renode cpuType (SecurCores: their M)
CORTEX_M_NAME = re.compile(r"^(?:C?M\d|SC\d|ARMV\d+(?:\.\d+)?M|STAR)")   # names of the Cortex-M class of cores
UNKNOWN_CORE = "cortex-m?"     # a Cortex-M-class name CORES does not list (ARMV81MML, STAR-MC1, a newer CMxx)
NO_CPU_NAME = ("OTHER",)       # CMSIS's "other": says nothing of the core
DEFAULT_CORE = "cortex-m4"     # a generated model's core when the SVD names none Renode knows
TRUSTZONE_CORES = {"cortex-m23", "cortex-m33", "cortex-m35p", "cortex-m52", "cortex-m55", "cortex-m85"}   # Armv8-M
SECURE_ALIAS_BIT = 1 << 28     # TrustZone: a peripheral is also at its base with this bit flipped (secure alias)


def core_of(name):
    """Renode cpuType a cpu name stands for: SVD names ('CM4', 'CM0PLUS'; 'M55-HE': a suffix after - or _ names a
    configuration of the core, not another core) and Renode's own ('cortex-m4f': the FPU names no other core).
    UNKNOWN_CORE for a Cortex-M-class name not in CORES, or a name that says nothing (cannot judge); None for
    another kind of core (RISC-V, Xtensa, Cortex-A) or no name."""
    n = (name or "").strip().strip('"').upper()
    if not n:
        return None
    renode = n.startswith("CORTEX-M")            # Renode's own spelling: a Cortex-M whatever follows
    if renode:
        n = "CM" + n[len("CORTEX-M"):]
    n = re.sub(r"[_\s]+(?=PLUS)", "", n)
    m = re.match(r"^C?(M\d+(?:PLUS|\+|P)?)F?(?:[-_\s].*)?$", n)
    key = "C" + m.group(1) if m else n.replace("_", "")
    if key in CORES:
        return CORES[key]
    return UNKNOWN_CORE if renode or CORTEX_M_NAME.match(n) or n in NO_CPU_NAME else None


RISCV_NAME = re.compile(r"^RV(32|64)([A-Z]+)(?:[-_\s].*)?$")   # an ISA string: RV32IMC, RV32EC, RV32IMAC
RISCV_EXTRAS = "_zicsr_zifencei"   # Renode's cpuType spells the CSR and fence extensions every MCU core has
RISCV_PRIV = "PrivilegedArchitecture.Priv1_11"


def riscv_type(name):
    """Renode RiscV32/RiscV64 cpuType for an ISA name ('RV32IMC' -> 'rv32imc_zicsr_zifencei'); None otherwise.
    A Renode spelling ('rv32imac_zicsr_zifencei') is returned as it is."""
    n = (name or "").strip().strip('"')
    if re.match(r"^rv(32|64)[a-z]+(_\w+)?$", n):
        return n
    m = RISCV_NAME.match(n.upper())
    return f"rv{m.group(1)}{m.group(2).lower()}{RISCV_EXTRAS}" if m else None


def core_lines(cpu: dict, override: str | None = None) -> tuple[list[str], str | None]:
    """The core part of a model and the block its peripherals' interrupts go to (None: no controller is
    modelled, so interrupt lines are left out). override (a datasheet's core) wins over the SVD's <cpu>."""
    name = override or cpu.get("name")
    rv = riscv_type(name)
    if rv:
        return ([f"cpu: CPU.RiscV{32 if rv.startswith('rv32') else 64} @ sysbus", f'    cpuType: "{rv}"',
                 f"    privilegedArchitecture: {RISCV_PRIV}", "    timeProvider: empty", ""], None)
    ctype = core_of(name)
    ctype = DEFAULT_CORE if ctype in (None, UNKNOWN_CORE) else ctype
    tick = ([f"// systickFrequency: {cpu['systick_note']}"] if cpu.get("systick") else
            [f"// systickFrequency not set ({cpu['systick_note']}): Renode's default is not this chip's clock, so "
             f"SysTick timing (HAL_Delay) is wrong"] if cpu.get("systick_note") else [])
    return (tick + ["nvic: IRQControllers.NVIC @ sysbus 0xE000E000",
             f"    priorityMask: 0x{(0xFF << (8 - (cpu.get('prio') or 3))) & 0xFF:X}"] +
            ([f"    systickFrequency: {cpu['systick']}"] if cpu.get("systick") else []) + ["    IRQ -> cpu@0", "",
             "cpu: CPU.CortexM @ sysbus", f'    cpuType: "{ctype}"', "    nvic: nvic", ""], "nvic")


def _alnum(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def wildcard(token):
    """A class or part family written with x for any one character after a digit or capital, or after such an
    x (K6xF, LPC43xx, EFR32xG2, STM32F7x6; not Xilinx or Murax): capitals and digits, each such x as '?'."""
    out, wild = "", False
    for i, ch in enumerate(token or ""):
        wild = ch == "x" and i > 0 and (token[i - 1].isdigit() or token[i - 1].isupper() or wild)
        out += "?" if wild else ch
    return re.sub(r"[^A-Z0-9?]", "", out.upper())


def _instance(token, device):
    """A class family (wildcard) read as the device spells it: K6xF on an MK64F12 -> K64F.  Otherwise, and when
    the device does not spell it, the token as _alnum gives it."""
    pat = wildcard(token)
    m = re.search(pat.replace("?", "."), device) if "?" in pat else None
    return m.group(0) if m else _alnum(token)


def _prefix(a, b):
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


def _common(a, b):
    """Longest run shared by two names: SAM4S ~ ATSAM4SD16C -> 5 (vendor prefixes like AT do not hide it)."""
    best = 0
    for i in range(len(a)):
        for j in range(len(b)):
            n = _prefix(a[i:], b[j:])
            best = max(best, n)
    return best


def vocabulary(known):
    """What kind of block each SVD name is, as Renode's namespace: TWI -> I2C, UARTE -> UART (from examples)."""
    v = {}
    for k in known:
        v.setdefault(k["stem"], {}).setdefault(k["type"].split(".")[0], 0)
        v[k["stem"]][k["type"].split(".")[0]] += 1
    return v


def _abbreviates(short, long):
    """WDT abbreviates WATCHDOG: same first letter, every letter of the short word is in the long one, and
    the long one is clearly longer (RTC is another block than RSTC, not its abbreviation)."""
    if len(short) < 2 or not long or short[0] != long[0] or len(long) - len(short) < MIN_ABBREVIATION_GAP:
        return False
    return all(short.count(ch) <= long.count(ch) for ch in set(short))


def _block_word(b, stem, group):
    """How well a class's block word (UART in NRF52840_UART) names the SVD block: shared prefix, or the
    whole SVD word when it abbreviates the class word."""
    best = 0
    for w in (_alnum(stem), _alnum(group)):
        best = max(best, _prefix(b, w), len(w) if _abbreviates(w, b) else 0)
    return best


def _acronym(text):
    """Gigabit Ethernet MAC -> GEM: the initials a block is often modelled under."""
    return "".join(w[0] for w in re.findall(r"[A-Za-z][A-Za-z0-9]*", text or "")).upper()


def _same_family(vendor, device):
    """A class's vendor token and the device are of one family unless their longest shared run ends on a
    letter and both go on with different digits: the family number differs from its first digit
    (IMXRT700 vs MIMXRT1064, STM32L0 vs STM32L151).  A later digit (NRF52840 vs NRF52833) is a sibling
    part, and a differing series letter (STM32WBA vs STM32U5) is not judged: Renode's ST classes span series."""
    best, end = 0, None
    for i in range(len(vendor)):
        for j in range(len(device)):
            n = _prefix(vendor[i:], device[j:])
            if n > best:
                best, end = n, (i + n, j + n)
    if not best:
        return False
    i, j = end
    return not (vendor[i - 1].isalpha() and i < len(vendor) and j < len(device)
                and vendor[i].isdigit() and device[j].isdigit())


# ARM PrimeCell blocks licensed into other vendors' chips keep the register names of ARM's manuals, which name
# the IP however the chip's vendor names the block: these sets (from those manuals) pick Renode's model of it.
PRIMECELL = {
    "UART.PL011": frozenset({"UARTDR", "UARTFR", "UARTIBRD", "UARTFBRD", "UARTLCR_H", "UARTCR", "UARTIMSC"}),
    "Timers.ARM_SP804_Timer": frozenset({"TIMER1LOAD", "TIMER1VALUE", "TIMER1CONTROL", "TIMER2LOAD"}),
    "Timers.PL031": frozenset({"RTCDR", "RTCMR", "RTCLR", "RTCCR"}),
}
PRIMECELL_WORD = {"UART.PL011": "uart", "Timers.ARM_SP804_Timer": "timer", "Timers.PL031": "rtc"}


def from_library(device, stem, group, vocab, catalogue, desc=None, regs=frozenset(), known=(), idx="",
                 layout=frozenset()):
    """The chip's own Renode class for a block no example shows, and the word to name it by (or None):
    the class's block word for an instance of the same kind (UARTE1 -> uart for NRF52840_UART).
    Vendor token: of the device's family (not IMXRT700 for an MIMXRT1064), and for a catch-all class of
    another series with examples (STM32L5_RCC for a G0: only the word RCC links them), only when an example
    has this block's registers at the same offsets (same names alone: L0 RCC is not L1 RCC); one the
    device name spells out whole (NRF in NRF52840) beats one that only shares a run with it (NRF54L),
    then the longer.  Then a block word naming the SVD block (TIMER -> NRF52840_Timer;
    TC for TC0: short, but the very name), the right kind (namespace), a class whose examples look somewhat
    like this block, the closer block word.  A class that matches only by kind is taken only when it is the
    vendor's one such class, and a catch-all namespace (Miscellaneous: a TRNG, an RCC) names no kind.
    A vendor token also counts as the device's when a chip of a related name uses it and is named by it
    (RenesasRA on renesas-r7fa2e1a9, for an R7FA6M5BH: part numbers that do not spell the class family).
    Failing all, a class named by the description's initials (licensed IP: Gigabit Ethernet MAC -> CadenceGEM)."""
    kinds = set(vocab.get(stem, {})) | set(vocab.get((group or "").upper(), {}))
    dev, scored, kin = re.sub(r"X{2,}", "", _alnum(device)), [], {}   # CH32V00xxx: placeholders spell no vendor (not XMC4XXX)
    for x in known:          # vendor tokens naming the example's chip: RenesasRA on renesas-r7fa2e1a9 (not Synopsys)
        v, chip = _alnum(_cls(x["type"]).partition("_")[0]), _alnum(x["chip"])
        if _common(v, chip) >= MIN_VENDOR_PREFIX:
            kin[v] = max(kin.get(v, 0), _common(chip, dev))
    for c in catalogue:
        if not _on_bus(c, catalogue):
            continue
        ns, _, typ = c.rpartition(".")
        vendor, _, block = typ.partition("_")
        v = _instance(vendor, dev)
        n = _prefix(v, dev)
        if not block and n >= MIN_VENDOR_PREFIX:    # one word (STM32F1GPIOPort): the block word follows what the
            block = vendor[n:]                       # device's name spells (STM32F1 of STM32F103: GPIOPort)
        p = max(_common(v, dev), kin.get(_alnum(vendor), 0))
        if p < MIN_VENDOR_PREFIX:
            continue
        like = any(_jaccard(regs, x["regs"]) >= MIN_CLASS_SIMILARITY for x in known if x["type"] == c)
        seen = [x for x in known if x["type"] == c]
        same_ip = any(_jaccard(layout, x["layout"]) >= MIN_LAYOUT_SIMILARITY for x in seen)
        if not same_ip and (not _same_family(v, dev) or (seen and v not in dev and ns in CATCH_ALL)):
            continue                             # another family's IP, or a catch-all class of another series
        b = _alnum(block)
        word = _block_word(b, stem, group)
        named = word >= MIN_VENDOR_PREFIX or (bool(b) and b in (_alnum(stem), _alnum(group)))
        own = v in dev and b in (_alnum(stem), _alnum(group))   # the device's vendor's class for this very block
        alike = any(_jaccard(layout, x["layout"]) >= MIN_CLASS_SIMILARITY for x in seen)
        refuted = bool(seen) and not alike       # its examples show what it models, and it is not this block
        if refuted and named and not own:
            continue                             # only named like it (DMAMUX for DMA)
        kind = (ns in kinds and ns not in CATCH_ALL) or \
            max(_prefix(_alnum(stem), _alnum(ns)), _prefix(_alnum(group), _alnum(ns))) >= MIN_VENDOR_PREFIX
        if not kind and not named:
            continue
        same = idx and max(_prefix(b, _alnum(stem)), _prefix(b, _alnum(group))) >= MIN_VENDOR_PREFIX
        scored.append(((v in dev, p), named, kind, like, word, -len(b), c, ns, block.lower() if same else None,
                       refuted, alike))
    if any(x[10] for x in scored):               # a class whose examples are this block outranks every class
        scored = [x for x in scored if not x[9]]  # whose examples are another (STMCAN, not STM32_FDCAN, for a bxCAN)
    if scored:
        best = max(scored)
        rivals = [x for x in scored if x[:4] == best[:4] and x[7] == best[7]]
        if best[1] or len(rivals) == 1:          # kind only: ambiguous when the vendor has several such classes
            return best[6], best[8]
        return None, None
    names = {r.split(".")[0].upper() for r in regs}
    for c, sig in PRIMECELL.items():             # ARM's licensed IP keeps ARM's register names (RP2040's UART)
        if c in catalogue and sig <= names:
            return c, PRIMECELL_WORD[c]
    acr = _acronym(desc)
    hits = [c for c in catalogue if len(acr) >= MIN_VENDOR_PREFIX and "_" not in c.rpartition(".")[2]
            and (re.search(r"([A-Z]{2,})$", c.rpartition(".")[2]) or [None, None])[1] == acr]
    return (hits[0], acr.lower()) if len(hits) == 1 else (None, None)


def _name(k, stem, idx, sn, word=None):
    """Renode name: the matched example's pattern (usart + 1); the library's word (uart + 1, gem); port
    letters stay capitals (PIOC -> pioC); else the SVD name."""
    if k["chip"] == "library" and word:
        return word + idx
    if k["chip"] != "library" and k["prefix"] is not None and idx:
        return k["prefix"] + idx
    return stem.lower() + idx if idx.isalpha() else sn.lower()


def _conn(k, role, known, catalogue, fallback=True):
    """Which output of the Renode class drives this interrupt: the matched example's choice, then any example
    of the class, then the output named like the role (EV -> EventInterrupt), then IRQ; else None (the line is
    left unwired and reported).
    Never an output the class does not have (Renode rejects the file)."""
    outs = catalogue[k["type"]]["outputs"] if isinstance(catalogue, dict) and k["type"] in catalogue else None
    ok = (lambda c: True) if outs is None else \
        (lambda c: all(x in outs for x in (_range_sources(c) or [c])) or (c == "" and len(outs) == 1))
    for src in [k] + [x for x in known if x["type"] == k["type"] and x is not k]:
        c = src["conns"].get(role)
        if c is not None and ok(c):
            return c
    if outs is None:
        return "IRQ" if fallback else None
    r = _alnum(role)
    fit = sorted((o for o in outs if len(r) >= 2 and _prefix(r, _alnum(o)) >= 2), key=lambda o: -_prefix(r, _alnum(o)))
    if fit:
        return fit[0]
    if not fallback:                             # a signal name (ST's EV, ER): only an output it names
        return None
    return "IRQ" if "IRQ" in outs else None      # a class's only output may be anything (Timer9Reset): unwired


def _on_bus(cls, catalogue):
    """The class takes a plain '@ sysbus <address>' registration (catalogue "bus"; a class the catalogue
    has no flag for is not judged).  Others register per region, under another block, or with no address."""
    return not isinstance(catalogue, dict) or catalogue.get(cls, {}).get("bus", True)


def _constructible(g, catalogue):
    """Some constructor of the class gets every required argument from the block's properties."""
    if not isinstance(catalogue, dict) or g["type"] not in catalogue or not catalogue[g["type"]]["ctors"]:
        return True                              # not in the library read: cannot judge, keep
    return any(all(p in g["props"] for p, req in ctor if req) for ctor in catalogue[g["type"]]["ctors"])


ENUMS: dict = {}                 # enum -> members, set by the caller from Renode's assemblies


def _enum_for(value, device, accepted=None):
    """STM32Series.F4 for an STM32F091 -> STM32Series.F0: the member the device name spells out, if the class
    is known to accept it (accepted: the members its examples use; a class may reject others at
    construction: STM32_CRC takes F0, F4 and WBA only).  Else the example's value stays."""
    enum, _, member = value.partition(".")
    members = ENUMS.get(enum)
    if not members or not member:
        return value
    dev = _alnum(device)
    named = [m for m in members if len(_alnum(m)) >= 2 and _alnum(m) in dev and (accepted is None or m in accepted)]
    return f"{enum}.{max(named, key=lambda m: len(m))}" if named else value


LINK_MAJORITY = 0.5   # wiring most examples of a class share (GPIO -> EXTI) is part of the class, not the chip


def _links_for(k, known):
    same = [x for x in known if x["type"] == k["type"]]
    have = {(c, s) for c, s, _ in k.get("links", [])}
    out = list(k.get("links", []))
    count = {}
    for x in same:
        for c, s, idx in {(c, s, tuple(i)) for c, s, i in x.get("links", [])}:
            count.setdefault((c, s, idx), 0)
            count[(c, s, idx)] += 1
    for (c, s, idx), n in sorted(count.items()):
        if (c, s) not in have and n > LINK_MAJORITY * len(same):
            out.append((c, s, list(idx)))
            have.add((c, s))
    return out


MIN_INSTANCE_EXAMPLES = 2     # examples that must all number a property by their instance to make it per-instance


def _number(v):
    """A repl value as a number, or None: '0x3' -> 3."""
    try:
        return _num(v)
    except (TypeError, ValueError):
        return None


def _instance_props(same):
    """Properties every numbered example of a class sets to its own instance number (portNumber 0x3 on
    PORT3; lettered instances like PORTA say nothing)."""
    out, n = None, 0
    for x in same:
        idx = _stem(x["svd_name"])[1]
        if not idx.isdigit():
            continue
        n += 1
        props = {p for p, v in x["props"].items() if _number(v) == int(idx)}
        out = props if out is None else out & props
    return out if out and n >= MIN_INSTANCE_EXAMPLES else set()


def _props_for(k, known, device, idx=""):
    """Constructor properties: a value that differs between chips using this class comes from the chip
    whose name is closest to this device (series: F0 for an STM32F0, not the F7 the registers matched);
    a property the examples set to their instance number takes this block's (portNumber of PORT3)."""
    props = dict(k["props"])
    same = [x for x in known if x["type"] == k["type"]]
    inst = _instance_props(same) & set(props) if idx.isdigit() else set()
    for prop in inst:
        props[prop] = f"0x{int(idx):X}" if props[prop].lower().startswith("0x") else str(int(idx))
    dev = _alnum(device)
    for prop in [p for p in props if p not in inst]:
        values = {x["props"].get(prop) for x in same if prop in x["props"]}
        if len(values) > 1:
            best = max((x for x in same if prop in x["props"]), key=lambda x: (_common(_alnum(x["chip"]), dev), x is k))
            props[prop] = best["props"][prop]
    return {p: _enum_for(v, device, {x["props"][p].partition(".")[2] for x in same if p in x["props"]} or None)
            for p, v in props.items()}


def _line_groups(irqs, stem):
    """Input line -> interrupt, from names that say which lines share it: EXTI0_1 -> 0, 1; EXTI4_15 -> 4..15;
    EXTI9_5 -> 5..9; EXTI3 -> 3."""
    out = {}
    for name, v in irqs.items():
        m = re.fullmatch(re.escape(stem) + r"(\d+(?:_\d+)*)", name.upper())
        if m:
            for i in _numbers(m.group(1).split("_")):
                out[i] = v
    return out


def _numbered(conn: str):
    """The numbered outputs a connection names: '3' -> [3], '[0-2, 5]' -> [0, 1, 2, 5], '[0x00-0x07]' (as RA's
    files write them) -> [0..7]; None for named ones."""
    body = conn[1:-1] if conn.startswith("[") else conn
    n = r"\s*(?:0[xX][0-9A-Fa-f]+|\d+)\s*"
    return _expand(body) if re.fullmatch(rf"{n}(?:-{n})?(?:,{n}(?:-{n})?)*", body or "x") else None


def _numbered_sources(k) -> set:
    """The numbered outputs the example wires (0 -> nvic@9, [1, 2] -> combiner@[0, 1]): {0, 1, 2}."""
    return {i for conn in list((k.get("ranges") or {})) + list((k.get("conns") or {}).values())
            for i in (_numbered(conn) or [])}


def _indexed_lines(irqs, pname, first):
    """Output number -> interrupt, from names that number what they serve after one common word:
    DMA1_Channel1, DMA1_Channel2_3, DMA1_Channel4_7 -> channels 1..7, channel 1 (or 0, if named) being output `first`.
    Numbers are read as _numbers reads them; a name of one channel wins over a shared
    one (DMA2_Channel5 over DMA2_Channel4_5).  {} unless every name is so numbered after the same word
    (CAN1_TX, CAN1_RX0, CAN1_RX1 are not) and at least two outputs are found."""
    found, words, parsed = {}, set(), []
    for name, v in irqs.items():
        m = re.fullmatch(r"([A-Za-z]+?)_?(\d+(?:_\d+)*)", _irq_key(name, pname))
        if not m:
            return {}
        nums = _numbers(m.group(2).split("_"))
        words.add(m.group(1).upper())
        parsed.append((nums, v))
    for nums, v in sorted(parsed, key=lambda t: -len(t[0])):
        for i in nums:
            found[i] = v
    if len(words) != 1 or len(found) < 2:
        return {}
    low = 0 if 0 in found else 1                # vendors number channels from 0 or from 1
    return {i - low + first: v for i, v in found.items()}


def _chunks(lines):
    """Consecutive runs as range connections: [0, 1, 2, 5] -> ('[0-2]', [0, 1, 2]), ('[5-5]', [5])."""
    out, run = [], []
    for i in lines:
        if run and i != run[-1] + 1:
            out.append((f"[{run[0]}-{run[-1]}]", run))
            run = []
        run.append(i)
    if run:
        out.append((f"[{run[0]}-{run[-1]}]", run))
    return out


def _range_targets(pattern, irqs, pname, taken=frozenset(), order=True):
    """Carry a learned source->line pattern over to this chip: by interrupt role, or else by order
    (the k-th distinct line there is the k-th lowest interrupt here not yet wired).  By role, a source whose
    role this chip has no interrupt for gets None (F429's EXTI 16-18, 22: PVD, RTC_Alarm, OTG_FS_WKUP,
    RTC_WKUP; an L0 has a PVD).  None when nothing fits."""
    roles = [r for _, r in pattern]
    best = None
    if any(r is not None for r in roles):           # a source the example's SVD names no interrupt for: None
        for key in (_irq_key, _irq_role):           # DMA1_Stream3 is Stream3 here, then any Stream
            by_role = {}
            for n, v in irqs.items():
                by_role.setdefault(key(n, pname), set()).add(v)
            got = [by_role.get(key(r, _owner(r, pname))) if r is not None else None for r in roles]
            got = [next(iter(g)) if g is not None and len(g) == 1 else None for g in got]
            if all(g is not None for g in got):
                return got
            if any(g is not None for g in got) and (best is None or sum(g is not None for g in got) >
                                                     sum(g is not None for g in best)):
                best = got
    distinct = sorted({v for v, _ in pattern})
    mine = sorted(set(irqs.values()) - set(taken))
    if order and len(distinct) == len(mine) and mine:
        m = dict(zip(distinct, mine))
        return [m[v] for v, _ in pattern]
    return best


def outside_svd(repl: dict, svd: dict) -> dict:
    """The platform's blocks no SVD address block covers (memories, core), name -> class: the platform's
    own, not the generator's to rename or replace."""
    spans = [(p["base"], p["base"] + (p["size"] or 1)) for p in svd["peripherals"].values()]
    return {n: e.get("type") for n, e in repl.items()
            if e.get("addr") is None or e["addr"] >= CORE_PRIVATE or not any(lo <= e["addr"] < hi for lo, hi in spans)}


def _cls(t):
    """Class name without namespace: shipped files write both Timers.STM32L_RTC and STM32L_RTC."""
    return (t or "").rpartition(".")[2]


def _line_outputs(k, role, sigs, known, catalogue) -> list:
    """The outputs of k's class to wire to one line: an output list an example learned for exactly these
    vendor signals (BRK+COM+TRG+UP), the output for the interrupt's role, and the output each vendor signal on
    the line names (F091 TIM1: BRK, UP, TRG and COM all on 13), each output once.  When the role's output is the
    class's default (STM32_Timer IRQ on TIM2's one line), it stands for the whole block: no per-signal outputs."""
    key = SIGNAL_SET.join(sigs)
    whole = next((x["conns"][key] for x in [k] + known if x["type"] == k["type"] and key in x["conns"]),
                 None) if len(sigs) > 1 else None            # learned only: never a name match on a joined key
    conn = _conn(k, role, known, catalogue)
    each = [c for sig in sigs for c in [_conn(k, sig, known, catalogue, fallback=False)] if c is not None] \
        if conn not in ("", "IRQ") else []
    conns, have = [], set()
    for c in ([whole] if whole else []) + ([conn] if conn is not None else []) + each:
        new = [x for x in (_range_sources(c) or [c]) if x not in have]
        if new and len(new) == len(_range_sources(c) or [c]):
            conns.append(c)
        else:                                    # a list part of which is already wired: its other outputs
            conns += new
        have |= set(new)
    return conns


def _build(sn, sp, k, score, known, catalogue, device):
    """The block for SVD peripheral sn as an instance of example k: its class, constructor properties,
    interrupts (by the example's wiring, carried over by role or by order) and links to other blocks."""
    stem, idx = _stem(sn)
    irqs, taken = {}, set()
    own_lines = {n: v for n, v in sp["irqs"].items() if n.upper() != sn.upper()}   # TIM16's own interrupt is no line 16
    library = k["chip"] == "library"
    peers = [x for x in known if x["type"] == k["type"]] if library else []
    numbered_cls = library and ((catalogue or {}).get(k["type"]) or {}).get("numbered")   # Renode's INumberedGPIOOutput
    numeric_ranges = numbered_cls or any(c.startswith("[") and _numbered(c) for x in [k] + peers
                                         for c in (x.get("ranges") or {}))
    named = _line_groups(own_lines, stem) if numeric_ranges else {}
    if library and named:                        # a class taken from the library: the SVD's names give its outputs
        whole = set(named) == set(range(max(named) + 1)) and not idx   # only as a whole set: an example's (L151's
        if not (any(set(named) == _numbered_sources(x) for x in peers) if peers else whole):  # EXTI: F103's file),
            named = {}                           # or with none, 0..n with no gap on a block with no instance number
                                                 # (H7's EXTI0-15: the numbers can only be lines). Not SAM E70's TC1
                                                 # (3-5) or TC0 (1-2), nor i.MX RT's PWM1_0-3 (IMXRT_PWM's outputs
                                                 # are not its submodules: Renode's file wires 2 to submodule 0's reload)
    sources = _numbered_sources(k)
    if sources and not named and sp.get("signals"):   # the vendor's per-signal table: CH1..CH7, EXTI0..EXTI15
        named = _indexed_lines(sp["signals"], "", min(sources))
    guessed = []
    if sources and not named:                    # DMA1_Channel2_3: channels 2 and 3 of the example's sources,
        named = _indexed_lines(own_lines, sn, min(sources))   # read from the interrupt's name: a guess, said so
        guessed += [(f"{sn} output {i}", v) for i, v in sorted(named.items())]
    for conn, src in _chunks(sorted(named)):
        irqs[conn] = [named[i] for i in src]
        taken |= set(irqs[conn])
    for conn, pattern in (k.get("ranges") or {}).items():
        if any(i in named for i in (_numbered(conn) or [])):
            continue                                 # the SVD names say where these lines go
        tg = _range_targets(pattern, sp["irqs"], sn, taken, order=False)
        if not tg or None in tg:                 # by order: the k-th line there is the k-th here, a guess
            by_order = _range_targets(pattern, sp["irqs"], sn, taken)
            if by_order != tg and by_order and None not in by_order:
                tg = by_order
                guessed += [(f"{sn} {conn}{BY_ORDER}", v) for v in sorted(set(tg))]
        srcs = _range_sources(conn)
        if tg and None in tg and srcs and len(srcs) == len(tg):    # only the sources whose role is here
            kept = [(x, t) for x, t in zip(srcs, tg) if t is not None]
            conn, tg = (kept[0][0] if len(kept) == 1 else f"[{', '.join(x for x, _ in kept)}]"), [t for _, t in kept]
        if tg and None not in tg:
            irqs[conn] = tg
            taken |= set(tg)
    signals = sp.get("signals") or {}
    unwired = []
    for iname, v in sorted(sp["irqs"].items(), key=lambda t: t[1]):
        if v in taken:
            continue
        conns = _line_outputs(k, _irq_role(iname, sn), sorted(x for x, sv in signals.items() if sv == v),
                              known, catalogue)
        if not conns:                                # no output of this class fits: unwired, and said so
            unwired.append((iname, v))
        for c in conns:
            srcs = _range_sources(c)
            if srcs is None:
                irqs.setdefault(c, []).append(v)
            elif c not in irqs:                      # [TriggerInterrupt, CommutationInterrupt] -> nvic@[45, 45]
                irqs[c] = [v] * len(srcs)
            elif v not in irqs[c]:                   # a list takes one line per output: a second line is unwired
                unwired.append((iname, v))
    props = _props_for(k, known, device, idx)
    mine = [int(x) for c in irqs for x in (_range_sources(c) or [c]) if x.isdigit()]
    same = [x for x in known if x["type"] == k["type"]]
    copied, sourced = [], []
    for prop in props:                           # numberOfChannels: in every example, the count of its numbered outputs
        if not prop.startswith(COUNT_PARAM):
            continue
        counts = [(_number(x["props"][prop]), len(_numbered_sources(x))) for x in same if prop in x["props"]]
        if mine and counts and all(a == b and b for a, b in counts):
            props[prop] = str(max(mine) + 1)
            sourced.append(prop)
        else:                                    # the example's, and said so.  Not the SVD's register array: an
            copied.append(prop)                  # SVD gives every instance its IP's largest (nRF52840 TIMER0-2: 6
                                                 # EVENTS_COMPARE, Renode's 4); generate() uses it only when no
                                                 # example sets the argument
    core_refs = [p for p in ((catalogue or {}).get(k["type"]) or {}).get("nvic_params", ()) if p not in props]
    for p in core_refs:                          # the class's constructor takes the core's NVIC (STM32L0_RCC systick):
        props[p] = "nvic"                        # it sets the SysTick's frequency as the firmware changes clocks
    wired = {n for nv in irqs.values() for n in nv}
    return {"type": k["type"], "addr": sp["base"], "size": sp["size"], "props": props, "core_refs": core_refs,
            "irqs": irqs, "unwired": unwired, "copied": copied, "sourced": sourced,
            "guessed": sorted([(i, v) for i, v in (sp.get("irq_guess") or {}).items() if v in wired] + guessed), "from": f"{k['chip']}:{k['renode_name']} ({score:.2f})",
            "example": (k["chip"], k["renode_name"]),
            "refprops": k.get("refprops", []) + core_refs, "deps": k.get("deps", {}), "links": _links_for(k, known),
            "stem": stem, "arrays": sp["arrays"], "alt": sp["alt"], "window": sp["window"], "svd": (sn, sp)}


def _wanted(g, prop, known):
    """Classes the examples of g's class give a reference property (rtcPeripheral -> STM32F4_RTC): a
    constructor takes only a block of its parameter's type (Renode rejects the file otherwise)."""
    return {_cls(x["reftypes"][prop]) for x in known if x["type"] == g["type"] and prop in x.get("reftypes", {})}


def _coupled(g, prop, known):
    """Properties that only mean something with reference prop (dmaChannel with dmaPeripheral: Renode
    rejects a channel with no DMA to use it): named with the reference's first word, and no example
    of the class has them without it."""
    lead = re.match(r"[a-z]+", prop)
    same = [x for x in known if x["type"] == g["type"]]
    return [q for q in g["props"] if q != prop and lead and q.startswith(lead.group(0))
            and all(prop in x["props"] for x in same if q in x["props"])]


def _base(h):
    """The SVD base address of a generated block (its address may be narrowed to its register window)."""
    return h["svd"][1]["base"] if h.get("svd") else h["addr"]


def _same_side(a, b):
    """Two blocks on one side of the TrustZone secure alias (both secure, or both non-secure)."""
    return not (_base(a) ^ _base(b)) & SECURE_ALIAS_BIT


def _twin(gen, m, among):
    """The block of among based at block m's secure alias (sec_dmamux1 for dmamux1), or None."""
    return next((o for o in among if o != m and _base(gen[o]) == _base(gen[m]) ^ SECURE_ALIAS_BIT), None)


def _retarget(gen, n, prop, tgt, known, tz, why=""):
    """Point block n's reference prop at the chip's block of the class its constructor takes, or drop it with
    the properties coupled to it.  One such block is the one; of several, the one named like the examples'
    target (dma for dma, not bdma), else the one at the examples' target address (a family keeps its address
    map: dmamux1 of an H7, not dmamux2), else on a TrustZone chip the one on n's side of the secure alias
    (dmamux for adc, sec_dmamux for sec_adc).  On a TrustZone chip a block also answers to the name and address
    of its twin at the secure alias (sec_dmamux1 is named like dmamux), so the side decides between the two.
    Still several, or none: dropped.  Returns the note."""
    g = gen[n]
    want = _wanted(g, prop, known)
    kind = "/".join(sorted(want)) or tgt
    fit = sorted(m for m, h in gen.items() if m != n and _cls(h["type"]) in want)
    at = {x["refaddrs"][prop] for x in known if x["type"] == g["type"] and prop in x.get("refaddrs", {})}
    views = lambda m: [m] + [t for t in [_twin(gen, m, fit) if tz else None] if t]
    pick, rule = fit, f"the chip's one {kind}"
    for label, keep in (("named like the examples' target",
                         lambda m: any(_stem(v)[0] == _stem(tgt or "")[0] for v in views(m))),
                        ("at the examples' target address", lambda m: any(_base(gen[v]) in at for v in views(m))),
                        ("on its side of the secure alias", lambda m: _same_side(gen[m], g))):
        if len(pick) <= 1 or label.endswith("alias") and not tz:
            break
        pick, rule = [m for m in pick if keep(m)] or pick, f"of {', '.join(fit)}, the one {label}"
    if len(pick) == 1:
        g["props"][prop] = pick[0]
        g.setdefault("refs", set()).add(prop)
        return f"{n}.{prop}: {tgt}{why} -> {pick[0]} ({rule})"
    for q in [prop] + _coupled(g, prop, known):
        g["props"].pop(q, None)
    g.get("refs", set()).discard(prop)
    if fit:
        return f"{n}.{prop}: {tgt}{why}; several {kind} here ({', '.join(fit)}), none singled out: dropped"
    return f"{n}.{prop}: {tgt}{why}; no {kind} here, dropped"


def _resolve_refs(gen, known, catalogue, device, reserved, tz=False):
    """Every property naming another block must name one of the class its constructor takes: keep a
    target of the right class; else give the target that class when its registers match an example of
    it (an F4 RTC matched as STM32L_RTC that STM32F4_RCC needs as STM32F4_RTC); else point to the chip's
    block of that class (dmaPeripheral: dma1, not the example's dma; _retarget); else drop the property and
    the ones coupled to it.  tz: the chip has TrustZone secure aliases; a kept target on the other side of the
    alias gives way to its twin on the referring block's side (sec_adc1: sec_dmamux1, not dmamux), when the
    chip has one of the same class.  Returns notes of what changed."""
    notes, retyped = [], set()
    pending = [n for n in gen if gen[n].get("refprops")]
    while pending:
        n = pending.pop(0)
        g = gen[n]
        for prop in g.pop("refprops", ()):
            tgt, want = g["props"].get(prop), _wanted(g, prop, known)
            have = gen[tgt]["type"] if tgt in gen else reserved.get(tgt) if isinstance(reserved, dict) else None
            if tgt in gen or tgt in reserved or tgt in CORE_BLOCKS:
                if not want or have is None or _cls(have) in want:
                    twin = _twin(gen, tgt, [m for m, h in gen.items() if m != n and h["type"] == have]) \
                        if tz and tgt in gen and not _same_side(gen[tgt], g) else None
                    if twin:                     # a secure block uses the secure view (sec_adc: sec_dmamux)
                        g["props"][prop] = twin
                        notes.append(f"{n}.{prop}: {tgt} -> {twin} (its twin on {n}'s side of the secure alias)")
                    g.setdefault("refs", set()).add(prop)
                    continue
            if tgt in gen and tgt not in retyped:
                sn, sp = gen[tgt]["svd"]
                cands = [(_jaccard(sp["regs"], x["regs"]), x) for x in known if _cls(x["type"]) in want]
                score, x = max(cands, key=lambda t: t[0], default=(0.0, None))
                if x is not None and score >= MIN_SIMILARITY:
                    old = gen[tgt]["type"]
                    gen[tgt] = {**_build(sn, sp, x, score, known, catalogue, device), "addr": gen[tgt]["addr"],
                                "size": gen[tgt]["size"]}
                    gen[tgt].pop("deps", None)
                    retyped.add(tgt)
                    pending.append(tgt)
                    notes.append(f"{tgt}: {old} -> {x['type']} ({n}.{prop} takes that class)")
                    g.setdefault("refs", set()).add(prop)
                    continue
            notes.append(_retarget(gen, n, prop, tgt, known, tz))
    return notes


def _drop_dangling(gen, known, reserved, notes, tz=False):
    """A reference to a block that was left out afterwards points to the chip's other block of the class it
    takes (_retarget), or goes, with the properties coupled to it."""
    changed = False
    for n, g in gen.items():
        for prop in sorted(g.get("refs", ())):
            tgt = g["props"].get(prop)
            if tgt not in gen and tgt not in reserved and tgt not in CORE_BLOCKS:
                changed = True
                notes.append(_retarget(gen, n, prop, tgt, known, tz, " left out"))
    return changed


PORT_SELECT = "EXTICR#"      # the register choosing which GPIO port drives each EXTI line (ST: SYSCFG, AFIO or EXTI)
PORT_STEM, LINE_STEM = "GPIO", "EXTI"


def _selects(regs) -> bool:
    """The block has the port-select register, under its own name or a group's (F3: SYSCFG_EXTICR1 in
    SYSCFG_COMP_OPAMP)."""
    return any(r == PORT_SELECT or r.endswith("_" + PORT_SELECT) for r in regs)


def _port_number(sn):
    """GPIO port sn's place in the port-select field: its letter's (PA 0, PF 5); None for an unlettered port."""
    idx = _stem(sn)[1]
    return ord(idx.upper()) - ord("A") if len(idx) == 1 and idx.isalpha() else None


# ----------------------------------------------------------------------------- our own models
OWN = os.environ.get("MODELGEN_OWN_MODELS", "1") != "0"   # =0: Renode's classes only (to compare)
REPO = Path(__file__).resolve().parents[2]
MODELS = REPO / "kicad_mcp" / "data" / "renode"   # our C# peripherals (Boardman<Name>.cs), compiled by Renode
NEEDS = "// needs: "             # a repl's line naming a C# file to compile (`include @`) before loading it


def _bits(shape, offset) -> int:
    """The bits the SVD's fields cover in the register at offset."""
    return sum(((1 << w) - 1) << lo for o, lo, w in shape if o == offset) if shape else 0


def _g0_exti(sp):
    """Constructor arguments of BoardmanExtiG0 for an SVD block of its layout, or None. The layout is
    RM0444's (G0), RM0490's (C0), RM0438's (L5), RM0456's (U5), RM0493's (WBA): RTSR1 0x00, FTSR1, SWIER1,
    RPR1, FPR1 at 4-byte steps, EXTICR1-4 0x60-0x6C, IMR1 0x80, EMR1 0x84; a second bank of lines where the
    SVD lists RTSR2 (and its four companions after it) and IMR2/EMR2. The lines are the fields the SVD gives."""
    lay = {}
    for n, o in sp.get("layout", ()):
        lay.setdefault(n, []).append(o)
    for v in lay.values():
        v.sort()
    first = {"RTSR#": 0x00, "FTSR#": 0x04, "SWIER#": 0x08, "RPR#": 0x0C, "FPR#": 0x10, "IMR#": 0x80}   # not EMR1:
    # the event mask has no part in interrupts, and G071's SVD lists it at IMR1's 0x80 (RM0444: 0x84)
    if any(lay.get(n, [None])[0] != o for n, o in first.items()) or lay.get("EXTICR#") != [0x60, 0x64, 0x68, 0x6C]:
        return None
    shape = sp.get("shape", ())
    imr1 = sp.get("named", {}).get("IMR1") or {}     # by name: G071's SVD lists EMR1 at IMR1's offset too
    resets = sp.get("reset_at", {})
    props = {"configurableLines1": f"0x{_bits(shape, 0x00):X}",
             "lines1": f"0x{imr1['bits'] if imr1.get('bits') else _bits(shape, 0x80):X}"}
    mask = imr1["reset"] if imr1.get("reset") is not None else resets.get(0x80)
    if mask:                                     # C0/G0/U0: the direct lines unmasked at reset (0xFFF80000)
        props["mask1Reset"] = f"0x{mask:X}"
    rt2 = lay["RTSR#"][1:]
    if rt2:
        x = rt2[0]
        if [lay.get(n, [None, None])[1:2] for n in ("FTSR#", "SWIER#", "RPR#", "FPR#")] != \
                [[x + 4], [x + 8], [x + 0x0C], [x + 0x10]]:
            return None                          # a second bank laid out otherwise: not this layout
        props.update(configurableLines2=f"0x{_bits(shape, x):X}", bank2Offset=f"0x{x:X}")
    im2 = lay["IMR#"][1:]
    if im2:
        if lay["EMR#"][1:2] != [im2[0] + 4]:
            return None
        props.update(lines2=f"0x{_bits(shape, im2[0]):X}", mask2Offset=f"0x{im2[0]:X}")
        imr2 = sp.get("named", {}).get("IMR2") or {}     # by name, as IMR1
        mask2 = imr2["reset"] if imr2.get("reset") is not None else resets.get(im2[0])
        if mask2:
            props["mask2Reset"] = f"0x{mask2:X}"
    return props


CHANNEL_IRQ = re.compile(r"_CH(?:ANNEL)?(\d+)$", re.I)      # GPDMA1_CH3, GPDMA1_Channel3


def _gpdma(sp):
    """Constructor arguments of BoardmanGpdma for an SVD block of its layout, or None: RM0481's (H5) and RM0456's
    (U5) GPDMA, MISR at 0x0C, then a bank of registers per channel from 0x50 on, 0x80 apart. The channels are the
    ones the SVD gives a control register."""
    lay = {}
    for n, o in sp.get("layout", ()):
        lay.setdefault(n, set()).add(o)
    channels = len(lay.get("C#CR", ()))
    bank = {"C#LBAR": 0x50, "C#FCR": 0x5C, "C#SR": 0x60, "C#CR": 0x64, "C#SAR": 0x9C, "C#DAR": 0xA0, "C#LLR": 0xCC}
    if not channels or lay.get("MISR") != {0x0C} or \
            any(lay.get(n) != {o + 0x80 * c for c in range(channels)} for n, o in bank.items()):
        return None
    return {"numberOfChannels": str(channels)}


# class: (C# file in MODELS, {"takes_ports", "takes_wire"}, constructor arguments for an SVD block or None)
OWN_MODELS = {
    "IRQControllers.BoardmanExtiG0": ("BoardmanExtiG0.cs", {"takes_ports", "takes_wire"}, _g0_exti),
    "DMA.BoardmanGpdma": ("BoardmanGpdma.cs", set(), _gpdma),
}


def own_models(gen, S) -> list:
    """Blocks Renode has no right class for, given ours: an EXTI of the C0/G0 layout (Renode's STM32F4_EXTI has
    no EXTICR or IMR1 there; STM32WBA_EXTI files rising edges as falling, keeps RPR1/FPR1 on a write of 1 and
    drops IMR1: reports/gpio_exti.md), and a GPDMA (Renode's runs a block without waiting for its peripheral's
    request: reports/newer_stm32.md). Lines the class does not have lose their interrupt wiring."""
    notes = []
    for n, g in gen.items():
        if not g.get("svd"):
            continue
        for cls, (_, _, fit) in OWN_MODELS.items():
            props = fit(g["svd"][1])
            if props is None:
                continue
            notes.append(f"{n}: {cls} (kicad_mcp/data/renode), not {g['type']} from {g.get('from')}: Renode has no class "
                         f"with this register layout's behaviour")
            g.update(type=cls, props=props, own=OWN_MODELS[cls][0], links=g.get("links", []), copied=[], assumed=[])
            g["from"] = f"own model, arguments from the SVD (was {g.get('from')})"
            mask = lambda b: int(props.get(f"lines{b}", "0"), 16) | int(props.get(f"configurableLines{b}", "0"), 16)
            if "numberOfChannels" in props:      # output k is channel k's interrupt, which the SVD names so
                for name, line in g["svd"][1].get("irqs", {}).items():
                    m = CHANNEL_IRQ.search(name)
                    if m:
                        g["irqs"].setdefault(m.group(1), []).append(line)
                        g["unwired"] = [u for u in g.get("unwired", ()) if u[0] != name]
            have = set(range(int(props["numberOfChannels"]))) if "numberOfChannels" in props else \
                {i + 32 * (b - 1) for b in (1, 2) for i in range(32) if mask(b) >> i & 1}
            dropped = sorted(int(c) for c in g["irqs"] if c.isdigit() and int(c) not in have)
            for c in dropped:
                g["irqs"].pop(str(c))
            if dropped:
                notes.append(f"{n}: lines {dropped} are not in the SVD's block: their interrupt wiring dropped")
            break
    return notes


def line_wires(gen) -> list:
    """A peripheral's wire into the EXTI (USART wake-up -> exti@26) carries the line number of the example's
    chip, whose EXTI table may differ: it is kept only on a line the SVD's IMR fields show (for our own EXTI,
    whose lines are known), and said to be copied."""
    notes = []
    for n, g in gen.items():
        if g.get("stem") == PORT_STEM:
            continue
        keep = []
        for c, t, ix in g.get("links", []):
            tg = gen.get(t.partition("#")[0])
            if not tg or tg.get("stem") != LINE_STEM or "#" in t:
                keep.append((c, t, ix))
                continue
            p = tg["props"] if tg.get("own") else None
            have = None if p is None else {i + 32 * (b - 1) for b in (1, 2) for i in range(32)
                                           if (int(p.get(f"lines{b}", "0"), 16) |
                                               int(p.get(f"configurableLines{b}", "0"), 16)) >> i & 1}
            ok = [i for i in ix if have is None or i in have]
            if len(ok) < len(ix):
                notes.append(f"{n}: {c or 'IRQ'} -> {t}@{sorted(set(ix) - set(ok))} dropped: no such line in the "
                             f"SVD's IMR fields")
            if ok:
                keep.append((c, t, ok))
                g.setdefault("copied_lines", []).append(f"{c or 'IRQ'} -> {t}@{', '.join(map(str, ok))}")
        g["links"] = keep
    return notes


EXTI_LINE_NAME = re.compile(r"EXTI(\d+)(?:_(\d+))?(?:_[A-Z]\w*)?$")   # EXTI2, EXTI9_5, EXTI0_1, EXTI2_TSC


def named_exti_lines(gen, raw) -> list:
    """An interrupt whose name says which EXTI lines raise it (EXTI2_TSC: line 2, on F3 listed under TSC) is
    the EXTI's, even when the SVD lists it under a block left out of the model: such a line was not wired at
    all (F3's line 2). Wired to the EXTI's numbered outputs, with the name as its only source: on Renode's
    class only a gap below its highest wired output (how many outputs it has is otherwise unknown: L151's
    STM32F4_EXTI with no wired outputs has no output 14); on ours only a line the SVD shows. raw: read_svd's
    peripherals, whose interrupt names chip_svd has not yet split among owners (EXTI2_TSC became TSC's)."""
    notes = []
    exti = [n for n, g in gen.items() if g.get("stem") == LINE_STEM and g.get("svd")]
    if len(exti) != 1:
        return notes
    g = gen[exti[0]]
    wired = {int(x) for c in g["irqs"] for x in (_range_sources(c) or [c]) if str(x).isdigit()}
    if len(wired) < sum(len(v) for v in g["irqs"].values()):     # named outputs: not a numbered-line class
        return notes
    if not g.get("own") and not wired:            # how many outputs the class has is unknown: add none
        return notes
    top = max(wired, default=-1)
    for owner, sp in raw.items():
        for iname, v in sp.get("irqs", {}).items():
            m = EXTI_LINE_NAME.match(iname)
            if not m:
                continue
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            for line in range(min(a, b), max(a, b) + 1):
                if line in wired or (not g.get("own") and line > top) or (g.get("own") and not _has_line(g["props"], line)):
                    continue
                wired.add(line)
                g["irqs"][str(line)] = [v]
                g.setdefault("guessed", []).append((iname, v))
                notes.append(f"{exti[0]}: output {line} -> line {v}, from the interrupt's name {iname} "
                             f"(the SVD lists it under {owner})")
    return notes


def _has_line(props, line) -> bool:
    b = line // 32 + 1
    return ((int(props.get(f"lines{b}", "0"), 16) | int(props.get(f"configurableLines{b}", "0"), 16))
            >> (line % 32)) & 1 == 1


# ----------------------------------------------------------------------------- event numbers (Renesas RA)
# An RA peripheral's interrupt reaches the ICU as an ELC event whose number differs per chip and is in no SVD.
# Renesas's FSP states it per MCU group (ra/fsp/src/bsp/mcu/<group>/bsp_elc.h: ELC_EVENT_SCI0_RXI = (0x098)),
# kept in EVENT_TABLES/<group>.h (modelgen/dl/fsp-elc, the FSP commit in its COMMIT file; not committed here).
EVENT_TABLES = Path(os.environ.get("MODELGEN_EVENTS", Path(__file__).resolve().parent.parent / "dl" / "fsp-elc"))
EVENT_PART = re.compile(r"^R7FA(\d[A-Z]\d)")          # R7FA4M1AB: group RA4M1 (Renesas part numbering)


def _event_file(svd_path):
    m = EVENT_PART.match(Path(str(svd_path).replace("\\", "/")).stem.upper())
    f = EVENT_TABLES / f"ra{m.group(1).lower()}.h" if m else None
    return f if f and f.exists() else None


def event_table(svd_path):
    """{event name: number} for the chip's MCU group, or None when no table is at hand."""
    f = _event_file(svd_path)
    if not f:
        return None
    return {n: int(v, 16) for n, v in re.findall(r"ELC_EVENT_(\w+)\s*=\s*\((0x[0-9A-Fa-f]+)\)", f.read_text())}


def event_groups(svd_path) -> bool:
    """The table lists events per IELSR group (ICU_EVENT_SCI0_RXI_GROUP0): the RA2 way of linking events."""
    f = _event_file(svd_path)
    return bool(f and re.search(r"ICU_EVENT_\w+_GROUP\d", f.read_text()))


def _sources(conn, n):
    return [str(x) for x in _expand(conn[1:-1])] if conn.startswith("[") else [conn] * n


def _event_name(name, num):
    """SCI0_RXI on block sci0 -> SCI{n}_RXI: the block's own instance number made a slot."""
    if num is not None and re.match(rf"^[A-Z]+{num}_", name):
        return re.sub(rf"^([A-Z]+){num}_", r"\1{n}_", name)
    return name


_EVENT_NAMES = {}
EVENT_EXAMPLES = 2   # chips that must show a class's event naming: with one, nothing could contradict it (an RA
                     # port pin's ICU_IRQn is the chip's own pin assignment, not the class's)


def event_names(known) -> dict:
    """{(class, target stem, output): event name template}, learned from the examples whose chip has an event
    table: the event names carrying each shipped link's number. A class's names are kept when EVENT_EXAMPLES
    chips show them and no output's names disagree between examples (an output may be shown by one chip only:
    RA2E1's GPT1-3 are not connected in its file, RA6M5's are)."""
    if id(known) in _EVENT_NAMES:
        return _EVENT_NAMES[id(known)][1]
    seen, chips, tables = {}, {}, {}
    for k in known:
        if k.get("svd_path") not in tables:
            tables[k.get("svd_path")] = event_table(k["svd_path"]) if k.get("svd_path") else None
        T = tables[k.get("svd_path")]
        if not T:
            continue
        inv = {}
        for nm, v in T.items():
            inv.setdefault(v, set()).add(nm)
        num = re.search(r"(\d+)$", k["renode_name"])
        num = num.group(1) if num else None
        for c, stem, idx in k.get("links", []):
            for src, v in zip(_sources(c, len(idx)), idx):
                key = (k["type"], stem, src)
                if v not in inv:                  # a number this chip's table lacks: no evidence either way
                    continue
                names = {_event_name(x, num) for x in inv[v]}
                seen[key] = seen[key] & names if key in seen else names
                chips.setdefault(key, set()).add(k["chip"])
    by_class = {}
    for key in seen:
        by_class.setdefault(key[:2], []).append(key)
    out = {}
    for keys in by_class.values():               # a class's naming: shown by EVENT_EXAMPLES chips, never contradicted
        if len(set().union(*(chips[k] for k in keys))) >= EVENT_EXAMPLES and all(seen[k] for k in keys):
            out.update({k: next(iter(seen[k])) for k in keys if len(seen[k]) == 1})
    _EVENT_NAMES[id(known)] = (known, out)
    return out


def event_links(gen, svd_path, known) -> list:
    """Links into the interrupt controller carry this chip's event numbers, looked up by the name the examples
    show for each output (iic0 ReceiveIRQ: IIC{n}_RXI, RA4M1's 0x35), instead of the example chip's numbers.
    An output whose event this chip lacks is not wired; one with no learned name keeps the example's number
    and says so. Where the example sets them, the controller's highestEventNumber becomes the table's highest
    event, numberOfExternalInterrupts its highest ICU_IRQn + 1, and a per-group eventToInterruptLink is dropped
    on a chip whose table has no groups."""
    T = event_table(svd_path)
    if not T:
        return []
    names = event_names(known)
    irqs = [int(m.group(1)) for x in T for m in [re.fullmatch(r"ICU_IRQ(\d+)", x)] if m]
    notes = []
    for n, g in gen.items():
        pr = g.get("props", {})
        fixed = []
        if "highestEventNumber" in pr:
            pr["highestEventNumber"] = f"0x{max(T.values()):X}"
            fixed.append("highestEventNumber")
        if "numberOfExternalInterrupts" in pr and irqs:
            pr["numberOfExternalInterrupts"] = str(max(irqs) + 1)     # ICU_IRQ0..15 (RA4M1 lacks 13): 16
            fixed.append("numberOfExternalInterrupts")
        if "eventToInterruptLink" in pr and not event_groups(svd_path):
            pr.pop("eventToInterruptLink")      # the example's per-group linking (RA2); this chip's table has no
            g.setdefault("defaulted", []).append("eventToInterruptLink")   # groups: the class's default
        if fixed or g.get("defaulted"):
            g.setdefault("tabled", []).extend(fixed)
            g["copied"] = [c for c in g.get("copied", []) if c not in fixed + g.get("defaulted", [])]
        if not g.get("links"):
            continue
        num = re.search(r"(\d+)$", n)
        num = num.group(1) if num else ""
        out = []
        for c, t, idx in g["links"]:
            stem = gen.get(t.partition("#")[0], {}).get("stem")
            pairs, kept = [], 0
            for src, v in zip(_sources(c, len(idx)), idx):
                tpl = names.get((g["type"], stem, src))
                if tpl is None:
                    pairs.append((src, v))
                    kept += 1
                elif tpl.replace("{n}", num) in T:
                    pairs.append((src, T[tpl.replace("{n}", num)]))
                else:
                    notes.append(f"{n}: {src} -> {t} not wired: this chip has no event {tpl.replace('{n}', num)}")
            if kept:
                g.setdefault("copied_events", []).append(c)
            if not c.startswith("["):
                out += [(c, t, [v]) for _, v in pairs[:1]]
                continue
            run = []
            for src, v in pairs + [(None, None)]:   # consecutive outputs stay one range
                if run and (src is None or int(src, 0) != int(run[-1][0], 0) + 1):
                    a, b = run[0][0], run[-1][0]
                    out.append((f"[{a}-{b}]" if a != b else f"[{a}]", t, [x for _, x in run]))
                    run = []
                if src is not None:
                    run.append((src, v))
        for t in {t for _, t, _ in out}:          # outputs the example left unlinked whose event this chip has
            stem = gen.get(t.partition("#")[0], {}).get("stem")
            have = {src for c, tt, idx in out if tt == t for src in _sources(c, len(idx))}
            for (ty, st, src), tpl in sorted(names.items()):
                ev = tpl.replace("{n}", num)
                if ty == g["type"] and st == stem and src not in have and ev in T and src.isdigit():
                    out.append((f"[{src}]", t, [T[ev]]))
                    notes.append(f"{n}: output {src} -> {t}@{T[ev]}: event {ev}, which the example did not link")
                elif ty == g["type"] and st == stem and src not in have and ev in T:
                    out.append((src, t, [T[ev]]))
                    notes.append(f"{n}: {src} -> {t}@{T[ev]}: event {ev}, which the example did not link")
        g["links"] = _merge_ranges(out)
    return notes


WIDTH_COUNT = re.compile(r"numberOf(\d+)BitChannels$")


def _width_counts(gen, svd_path) -> list:
    """numberOf32BitChannels/numberOf16BitChannels on a block whose SVD instances are named by width and channel
    (RA's GPT320, GPT164: 32-bit channel 0, 16-bit channel 4). The class numbers channels in one row, widest
    first, so a width's count is the channels from its first to the next width's first (RA2E1: GPT320 and
    GPT164-169 give 4 and 6, channels 1-3 empty), and the last width's runs to its highest channel."""
    names = set(read_svd(Path(svd_path))["peripherals"])
    notes = []
    for n, g in gen.items():
        m = re.match(r"^([A-Z]+)\d", g["svd"][0]) if g.get("svd") else None
        prms = {int(w.group(1)): prm for prm in g.get("props", {}) for w in [WIDTH_COUNT.match(prm)] if w}
        if not (m and prms):
            continue
        chans = {w: sorted(int(x[len(m.group(1)) + len(str(w)):]) for x in names
                           if re.fullmatch(rf"{m.group(1)}{w}\d", x)) for w in prms}
        if not all(chans.values()):
            continue
        order = sorted(prms, key=lambda w: chans[w][0])
        for i, w in enumerate(order):
            count = (chans[order[i + 1]][0] if i + 1 < len(order) else chans[w][-1] + 1) - chans[w][0]
            prm = prms[w]
            if str(count) != str(g["props"][prm]):
                notes.append(f"{n}: {prm} {g['props'][prm]} -> {count}, from the SVD's {m.group(1)}{w}n channels")
            g["props"][prm] = str(count)
            g.setdefault("tabled_svd", []).append(prm)
            g["copied"] = [c for c in g.get("copied", []) if c != prm]
    return notes


def _merge_ranges(links):
    """[0-3] and [4] to one target become [0-4]: consecutive numbered outputs to one block, as Renode's files write them."""
    named = [l for l in links if not l[0].startswith("[")]
    by_t = {}
    for c, t, idx in links:
        if c.startswith("["):
            by_t.setdefault(t, []).extend(zip((int(x, 0) for x in _sources(c, len(idx))), idx))
    out = list(named)
    for t, pairs in by_t.items():
        run = []
        for src, v in sorted(pairs) + [(None, None)]:
            if run and (src is None or src != run[-1][0] + 1):
                a, b = run[0][0], run[-1][0]
                out.append((f"[{a}-{b}]" if a != b else f"[{a}]", t, [x for _, x in run]))
                run = []
            if src is not None:
                run.append((src, v))
    return out


def needs(repl) -> list:
    """The C# files a repl's NEEDS lines name, as paths: relative to the repl, else to the repository. A caller
    includes each once per Renode process (compiling a class twice fails)."""
    out = []
    for line in Path(repl).read_text(encoding="utf-8").splitlines():
        if line.startswith(NEEDS):
            f = line[len(NEEDS):].strip()
            here = Path(repl).resolve().parent / f
            out.append(here if here.exists() else REPO / f)
    return out


def port_routing(gen, S, known) -> list:
    """GPIO pin -> EXTI line wiring, from where the chip's SVD puts the port-select register (PORT_SELECT).
    The class-level GPIO -> EXTI links (_links_for) are the starting point; then
    - the port select is in a block whose Renode class takes one input per port in Renode's own files
      (STM32_SYSCFG on F4, F7, H7; STM32WBA_EXTI): port k goes to that block's input k
      (gpioPortB [0-15] -> syscfg#1@[0-15]), and that block to the EXTI as its examples are;
    - otherwise every port goes to the EXTI lines directly, all ports on one line per pin, said so;
    - a block of a per-port class whose SVD has no port-select register here (a C0's SYSCFG) is no
      route to the EXTI: its links to it go.
    k is the letter's place; it counts as the SVD's when the field's listed values are exactly those places."""
    notes = []
    blocks = {n: g for n, g in gen.items() if g.get("svd")}
    exti = [n for n, g in blocks.items() if g.get("stem") == LINE_STEM]
    if len(exti) != 1:
        return notes
    exti = exti[0]
    takes_ports = {k["type"] for k in known if k.get("port_inputs")} | \
        {c for c, (_, how, _) in OWN_MODELS.items() if "takes_ports" in how}
    takes_wire = {k["type"] for k in known if k.get("receives")} | \
        {c for c, (_, how, _) in OWN_MODELS.items() if "takes_wire" in how}
    selectors = [n for n, g in blocks.items() if _selects(g["svd"][1]["regs"])]
    if exti in selectors:                        # the EXTI's own (C0, G0, L5, U5: and SEC_EXTI is its twin)
        selectors = [exti]
    elif len(selectors) > 1:                     # a TrustZone chip's SYSCFG and SEC_SYSCFG: the EXTI's side
        selectors = [n for n in selectors if _same_side(gen[n], gen[exti])]
    sel = selectors[0] if len(selectors) == 1 else None
    by_port = sel is not None and gen[sel]["type"] in takes_ports
    ports = sorted(n for n, g in blocks.items() if g.get("stem") == PORT_STEM)
    named = [n for n in ports if sel and any(re.search(rf"\b{n}\b", str(v)) for v in gen[sel]["props"].values())]
    if sel and sel != exti and named:            # the port-select block names the ports in a property (F1's
        for n in ports:                          # STM32F1AFIO gpioPorts): it selects the port itself
            gone = [l for l in gen[n].get("links", []) if l[1].partition("#")[0] in (exti, sel)]
            gen[n]["links"] = [l for l in gen[n].get("links", []) if l not in gone]
        notes.append(f"ports: no links to {exti}: {sel} ({gen[sel]['type']}) takes {', '.join(named)} "
                     f"as a property and selects the port itself")
        return notes
    for n, g in blocks.items():
        if n != sel and g["type"] in takes_ports and n != exti and n not in ports:
            gone = [l for l in g.get("links", []) if l[1] == exti]
            if gone:
                g["links"] = [l for l in g["links"] if l not in gone]
                notes.append(f"{n}: link to {exti} dropped: its SVD block has no {PORT_SELECT} register "
                             f"(the port select is in {sel or 'no single block'})")
    numbers = {n: _port_number(gen[n]["svd"][0]) for n in ports}
    listed = gen[sel]["svd"][1].get("select_values") if sel else None
    sourced = listed is not None and set(listed) == {v for v in numbers.values() if v is not None}
    routed = []
    olds = {n: [l for l in gen[n].get("links", []) if l[1].partition("#")[0] in (exti, sel)] for n in ports}
    holders = {x["stem"] for x in known if _selects(x["regs"])} | {LINE_STEM}
    tmpl = next((o[0] for o in olds.values() if o), None) or next(
        ((c, None, ix) for x in known if x["stem"] == PORT_STEM for c, st, ix in x.get("links", []) if st in holders),
        None)                                    # a port whose example linked a block kind this chip names
    for n in ports:                              # otherwise (SYSCFG vs SYSCFG_COMP_OPAMP) is still a port
        g = gen[n]
        old = olds[n]
        if not old and not tmpl:
            continue
        conn, _, ix = old[0] if old else tmpl
        g["links"] = [l for l in g["links"] if l not in old]
        if by_port and numbers[n] is not None:
            g["links"].append((conn, f"{sel}#{numbers[n]}", ix))
            routed.append(f"{n} {numbers[n]}")
        else:
            why = (f"{gen[sel]['type']} ({sel}, which holds {PORT_SELECT}) takes no per-port input in Renode's "
                   f"files" if sel else f"the SVD has no single block with {PORT_SELECT}")
            if gen[exti]["type"] in takes_wire:
                g["links"].append((conn, exti, ix))
                notes.append(f"{n}: pins -> {exti} lines directly, every port on the same lines: {why}")
            else:
                notes.append(f"{n}: pins not wired to {exti}: {why}, and {gen[exti]['type']} takes no plain wire")
    if routed:
        notes.append(f"port select in {sel}: " + ", ".join(routed) + " (port number: "
                     + ("the SVD's values for the field" if sourced else "the letter's place; no table states it")
                     + ")")
    if routed and sel != exti and not any(l[1] == exti for l in gen[sel].get("links", [])):
        ex = next((k for k in known if k["type"] == gen[sel]["type"] and k.get("port_inputs")
                   and any(s == LINE_STEM for _, s, _ in k.get("links", []))), None)
        if ex:
            conn, _, ix = next(l for l in ex["links"] if l[1] == LINE_STEM)
            gen[sel].setdefault("links", []).append((conn, exti, list(ix)))
            notes.append(f"{sel}: {conn} -> {exti}, as {ex['chip']}'s {ex['renode_name']}")
    return notes


def generate(svd_path, known, catalogue=(), reserved=(), core=None, manual=None) -> tuple[dict, list[str]]:
    """{renode name: {"type", "addr", "size", "props", "irqs": {conn: [n]}, "from", "base": its SVD base address,
    "registers": (first, end) address of its registers}}, and the SVD
    peripherals with no known block (left out: Renode treats their addresses as unimplemented).
    A block no example matches may still get the chip's own class from Renode's library (catalogue).
    reserved: blocks the rest of the platform declares (memories; name -> class): peripherals do not take
    their names, and a reference or required constructor argument of that name is linked to them.
    core: the chip's core as its datasheet names it, when the SVD's <cpu> is missing or wrong (kept as model["core"]).
    manual: the chip's reference manual (document id) when ST's data names none: for the reset clock."""
    S = chip_svd(svd_path)
    vocab = vocabulary(known)
    device = S["name"] or Path(svd_path).name
    gen, missing, used = {}, [], set()
    for sn, sp in sorted(S["peripherals"].items(), key=lambda t: t[1]["base"]):
        if sp["base"] >= CORE_PRIVATE:
            continue
        stem, idx = _stem(sn)
        k, score, word = *nearest(known, stem, sp["regs"], sn, sp.get("shape", ())), None
        by_shape = by_role = False
        if _selects(sp["regs"]) and stem != LINE_STEM and (k is None or not _selects(k["regs"])):
            holders = [x for x in known if _selects(x["regs"]) and x["stem"] != LINE_STEM
                       and not x["type"].startswith(("Memory.", "Python."))]   # a placeholder models nothing
            if holders:                          # the block the port select is in: its role decides (F3's
                k = max(holders, key=lambda x: (bool(x.get("port_inputs")), _jaccard(sp["regs"], x["regs"]),
                                                x["svd_name"] == sn))
                score, by_role = _jaccard(sp["regs"], k["regs"]), True   # SYSCFG_COMP_OPAMP, H7's SYSCFG)
        if k is None:
            k, s = nearest_by_shape(known, sp.get("shape", frozenset()), stem)
            if k is not None:
                score, by_shape = s, True
        if k is None:
            c, word = from_library(S["name"] or Path(svd_path).name.split(".")[0], stem, sp["group"], vocab,
                                   catalogue, sp.get("desc"), sp["regs"], known, idx, sp["layout"])
            if c is None:
                import readyrcc                  # no class: an RCC's ready flags, from the SVD's fields (ours)
                ra = readyrcc.args(svd_path, sn) if OWN else None
                name = sn.lower() if ra else None
                if ra and name not in used and name not in reserved:
                    used.add(name)
                    gen[name] = {"type": readyrcc.CLASS, "addr": sp["base"], "size": sp["size"], "props": ra,
                                 "irqs": {}, "own": readyrcc.FILE, "links": [], "copied": [], "assumed": [],
                                 "from": "own model, arguments from the SVD's fields (no Renode class fits)",
                                 "svd": (sn, sp), "stem": stem, "arrays": sp["arrays"], "alt": sp["alt"],
                                 "window": sp["window"],
                                 "unwired": sorted(sp["irqs"].items())}
                    continue
                missing.append(sn)
                continue
            k, score = {"type": c, "prefix": None, "props": {}, "conns": {}, "chip": "library", "renode_name": c}, 0.0
        if not _on_bus(k["type"], catalogue):     # the example registers it per region (NXPGPIOPort: gpio + port)
            missing.append(f"{sn} ({k['type']}: no plain bus registration)")
            continue
        name = _name(k, stem, idx, sn, word)
        if name in used or name in reserved:
            name = sn.lower()
        if name in used or name in reserved:
            name = f"{name}_{_alnum(k['type'].rpartition('.')[2]).lower()}"
        used.add(name)
        gen[name] = _build(sn, sp, k, score, known, catalogue, device)
        if by_shape:
            gen[name]["from"] += " by layout"
        if by_role:
            gen[name]["from"] += f" by its {PORT_SELECT} register"
    spans = [(g["addr"], g["addr"] + (g["size"] or 1)) for g in gen.values()]
    for g in list(gen.values()):                 # a memory a block needs is placed where the example had it,
        for dep, d in g.pop("deps", {}).items():  # unless the platform has its own of that name (flash)
            a = g["addr"] + d["rel"]
            free = all(not (lo < a + (d["size"] or 1) and a < hi) for lo, hi in spans)
            if dep not in gen and dep not in reserved and free:
                gen[dep] = {"type": d["type"], "addr": a, "size": d["size"], "props": dict(d["props"]), "irqs": {},
                            "from": f"dependency of {g['type']}"}
                spans.append((a, a + (d["size"] or 1)))
    tz = core_of(core or S["cpu"]["name"]) in TRUSTZONE_CORES
    own = own_models(gen, S) if OWN else []
    notes = own + _resolve_refs(gen, known, catalogue, device, reserved, tz)
    for n, g in gen.items():                     # a required argument naming another block: link it when it exists
        for ctor in (catalogue.get(g["type"], {}).get("ctors", []) if isinstance(catalogue, dict) else []):
            for prm, req in ctor:
                if req and prm not in g["props"] and prm != n and (prm in gen or prm in CORE_BLOCKS or prm in reserved):
                    g["props"][prm] = prm
                    g.setdefault("refs", set()).add(prm)
                elif req and prm not in g["props"] and _count(prm, g.get("arrays", {})):
                    g["props"][prm] = _count(prm, g["arrays"])   # the SVD's array, sized for the IP's largest
                    g.setdefault("assumed", []).append(prm)       # instance: needed to construct, not stated
    by_stem = {}
    for n, g in gen.items():
        by_stem.setdefault(g.get("stem"), []).append(n)
    shown = {k["type"] for k in known}           # a class whose examples never take a wire from another block
    takes = {k["type"] for k in known if k.get("receives")}   # (STM32WBA_EXTI: no plain wire) gets none here
    port_takers = {k["type"] for k in known if k.get("port_inputs")}   # ... but one input per GPIO port
    for n, g in gen.items():                     # wiring to another block, when this chip has exactly one such block
        outs = catalogue.get(g["type"], {}).get("outputs") if isinstance(catalogue, dict) else None
        wired = []
        for c, stem, idx in g.pop("links", []):
            tgt = by_stem.get(stem, [])
            if len(tgt) == 1 and gen[tgt[0]]["type"] in shown and gen[tgt[0]]["type"] not in takes \
                    and not (g.get("stem") == PORT_STEM and gen[tgt[0]]["type"] in port_takers):   # port_routing's
                notes.append(f"{n}: {c or 'IRQ'} -> {tgt[0]} dropped: no example of {gen[tgt[0]]['type']} takes a wire")
                continue
            if len(tgt) == 1 and (outs is None or c in outs or c.startswith("[") or (c == "" and len(outs) == 1)):
                wired.append((c, tgt[0], idx))
        g["links"] = wired
        if outs and len(outs) == 1:              # the default output is the only one: one name for it
            if "" in g["irqs"]:
                g["irqs"].setdefault(outs[0], []).extend(g["irqs"].pop(""))
            g["links"] = [(outs[0] if c == "" else c, tg, ix) for c, tg, ix in g["links"]]
    while True:                                  # leaving a block out can strand a reference to it: repeat
        gone = [n for n, g in gen.items() if not _constructible(g, catalogue)]
        for name in gone:
            missing.append(f"{name} ({gen.pop(name)['type']}: constructor arguments unknown)")
        alts = _alternates(gen)
        for name in alts:
            missing.append(f"{name} (alternate view of an address another block takes)")
            gen.pop(name)
        dangling = _drop_dangling(gen, known, reserved, notes, tz)
        if not (gone or alts or dangling):
            break
    notes += port_routing(gen, S, known)
    notes += line_wires(gen)
    notes += named_exti_lines(gen, read_svd(Path(svd_path))["peripherals"])
    notes += _width_counts(gen, svd_path)
    if vendor_tables():                          # ST's pin table: timer <-> GPIO alternate-function links
        import pinlinks
        notes += pinlinks.links(gen, read_svd(Path(svd_path))["name"] or "", pinlinks.model_for(known))
        import dmalinks                          # ST's DMA table: peripheral -> DMA/DMAMUX, DMAMUX -> DMA links
        notes += dmalinks.links(gen, read_svd(Path(svd_path))["name"] or "", dmalinks.model_for(known),
                                catalogue if isinstance(catalogue, dict) else None)
        import extilines                         # the reference manual's EXTI table: peripheral -> EXTI line links
        notes += extilines.links(gen, read_svd(Path(svd_path))["name"] or "", extilines.model_for(known))
        notes += extilines.route(gen, read_svd(Path(svd_path))["name"] or "", svd_path)
    notes += event_links(gen, svd_path, known)
    for n, g in gen.items():                     # a link to a block left out goes with it
        for c, t, ix in g.get("links", []):
            if t.partition("#")[0] not in gen:
                notes.append(f"{n}: {c or 'IRQ'} -> {t} left out, link dropped")
        g["links"] = [(c, t, ix) for c, t, ix in g.get("links", []) if t.partition("#")[0] in gen]
    _windows(gen, S["peripherals"])
    for g in gen.values():
        if g.get("svd"):
            g["base"] = _base(g)
        if g.get("window") and g.get("svd"):      # where the registers are: what the block really models
            g["registers"] = (g["base"] + g["window"][0], g["base"] + g["window"][1])
        for key in ("arrays", "alt", "window", "svd", "refs"):
            g.pop(key, None)
    import resetclock                            # the NVIC's SysTick counts the core clock: the reset one, from the manual
    hz, why = resetclock.reset_clock(device, manual)
    cpu = dict(S["cpu"], systick=hz, systick_note=why)
    return {"cpu": cpu, "core": core, "peripherals": gen, "notes": notes, "reserved": sorted(reserved)}, missing


def models(g, addr, known):
    """Generated block g models the register at addr: the example it was built from (any example of its class
    for a library class) has a register at that offset of its SVD block, and the example's own chip registers
    no other block there (f746's pwrCr1 is a flipflop shim for PWR's CR1 with another shim on CSR1: a PWR built
    from it models CSR1 no more than it did; another chip's PWR shim says nothing of this one)."""
    if g.get("base") is None:
        return False
    o = addr - g["base"]
    xs = [x for x in known if (x["chip"], x["renode_name"]) == g.get("example")] or \
        [x for x in known if x["type"] == g["type"]]
    return any(o in {off for _, off in x["layout"]} and o not in x.get("shadowed", ()) for x in xs)


COUNT_PARAM = "numberOf"      # constructor argument counting a register array: numberOfEvents <- EVENTS_COMPARE[6]


def _count(prm, arrays):
    """numberOfEvents -> the largest SVD register array named for EVENT (TIMER EVENTS_COMPARE[%s] dim 6)."""
    if not prm.startswith(COUNT_PARAM) or len(prm) == len(COUNT_PARAM):
        return None
    thing = prm[len(COUNT_PARAM):].upper()
    thing = thing[:-1] if thing.endswith("S") else thing
    dims = [d for n, d in arrays.items() if thing in n]
    return max(dims) if dims else None


def _alternates(gen):
    """SVDs describe one address as several blocks (UART0 / UARTE0, SPI0 / TWI0): one Renode block may
    sit there.  Keep the kind (class) that has the fewest other homes on the chip, so every kind the chip
    has stays reachable; then the primary view (no alternatePeripheral), then the name.  Returns the losers."""
    by_addr, homes = {}, {}
    for n, g in gen.items():
        by_addr.setdefault(g["addr"], []).append(n)
        homes.setdefault(g["type"], set()).add(g["addr"])
    out = []
    for names in by_addr.values():
        if len(names) > 1:
            keep = min(names, key=lambda n: (len(homes[gen[n]["type"]]), gen[n].get("alt") is not None, n))
            out += [n for n in names if n != keep]
    return out


REGISTER_WINDOW_ALIGN = 0x100   # a block narrowed to its registers starts and ends on this boundary
WORD = 4                        # unless that still overlaps a neighbour: then it ends on a word boundary


def _overlapping(boxes):
    """Names whose (addr, size) boxes overlap another's at a different base."""
    items, out = list(boxes.items()), set()
    for i, (a, (aa, sa)) in enumerate(items):
        for b, (ab, sb) in items[i + 1:]:
            if aa != ab and aa < ab + sb and ab < aa + sa:
                out |= {a, b}
    return out


def _windows(gen, svd_peripherals):
    """SVD peripherals at different bases whose address blocks overlap (P0 0x50000000 +0x1000, P1 0x50000300):
    the address blocks cannot both be true, so each such block takes the window its registers occupy (P0
    at +0x500), widened to REGISTER_WINDOW_ALIGN; where the widened windows still overlap (SAM4S RSTC
    0x400E1400 and RTC 0x400E1460, 0x10 apart in 0x200 blocks), the exact register window.  Judged on all
    the SVD's peripherals: a block must not cover a neighbour's registers even when that one is left out."""
    boxes = {n: (p["base"], p["size"]) for n, p in svd_peripherals.items() if p.get("size") and p.get("window")}
    clash = _overlapping(boxes)

    def narrow(n, align):
        lo, hi = svd_peripherals[n]["window"]
        lo -= lo % align
        hi += -hi % align
        return boxes[n][0] + lo, hi - lo
    wide = {n: narrow(n, REGISTER_WINDOW_ALIGN) if n in clash else boxes[n] for n in boxes}
    tight = _overlapping(wide) & clash
    for g in gen.values():
        n = g.get("svd", ("",))[0]
        if n in clash:
            g["addr"], g["size"] = narrow(n, WORD) if n in tight else wide[n]


def write_repl(model: dict, path: Path) -> str:
    text = repl_text(model)
    Path(path).write_text(text, encoding="utf-8")
    return text


def provenance(p: dict) -> list[str]:
    """Comment lines saying what in a block no source states: lines wired only because an interrupt's name names
    the block, lines left unwired because no output of the class fits, counts copied from the example."""
    out = [f"// {i.removesuffix(BY_ORDER)} (line {v}): wired by order (the example's k-th line is this chip's k-th); "
           f"no table states it" if i.endswith(BY_ORDER) else
           f"// {i} (line {v}): wired from the interrupt's name alone; no table states it" for i, v in p.get("guessed", ())]
    out += [f"// {i} (line {v}): not wired; no output of {p['type']} is known to drive it" for i, v in p.get("unwired", ())]
    out += [f"// {c}: the example's value; this chip's sources do not state it" for c in p.get("copied", ())]
    out += [f"// {c}: nvic, the parameter's type is one the NVIC implements (from {p['type']}'s constructor)"
            for c in p.get("core_refs", ())]
    out += [f"// {w}: the example's EXTI line, from {p.get('from', 'the example')}; no table states it for this chip"
            for w in p.get("copied_lines", ())]
    out += [f"// {c}: from this chip's event table (FSP bsp_elc.h)" for c in p.get("tabled", ())]
    out += [f"// {c}: from the channel numbers of the SVD's instances of that width" for c in p.get("tabled_svd", ())]
    out += [f"// {c}: left at the class's default; the example's value is for events linked by group, and this "
            f"chip's event table (FSP bsp_elc.h) has no groups" for c in p.get("defaulted", ())]
    out += [f"// {c} -> event: the example's number; no event name is learned for this output, so this chip's "
            f"table could not be read for it" for c in p.get("copied_events", ())]
    out += [f"// {c}: the size of the SVD's register array, which is the IP's largest; assumed so the block can be "
            f"built, not stated for this instance" for c in p.get("assumed", ())]
    return out


def repl_text(model: dict, core: bool = True) -> str:
    """The model as a .repl. model["core"] (a datasheet's core name) overrides the SVD's <cpu>; with a core
    that has no modelled interrupt controller (RISC-V here), interrupt lines to it are left out and counted
    in model["irqs_dropped"]."""
    out = [f"{NEEDS}{MODELS.relative_to(REPO).as_posix()}/{f}" for f in sorted({p["own"] for p in model["peripherals"].values() if p.get("own")})]
    lines, target = core_lines(model["cpu"], model.get("core"))
    out += lines if core else []
    target = target if core else "nvic"          # a hybrid keeps the shipped core and its nvic
    model["irqs_dropped"] = 0
    wires = _combined(model, target) if target else {}
    for name, (lines, inputs) in sorted(wires.get("combiners", {}).items(), key=lambda t: t[1][0]):
        out += [f"{name}: {COMBINER} @ none", f"    numberOfInputs: {inputs}", f"    -> {target}@{lines}", ""]
    later = {}
    for name, p in sorted(model["peripherals"].items(), key=lambda t: t[1]["addr"]):
        out += provenance(p)
        at = f"<0x{p['addr']:08X}, +0x{p['size']:X}>" if p.get("size") else f"0x{p['addr']:08X}"
        out.append(f"{name}: {p['type']} @ sysbus {at}")
        out += [f"    {k}: {v}" for k, v in p["props"].items()]
        targets = {}
        for conn, nv in p["irqs"].items():
            if target is None:
                model["irqs_dropped"] += len(nv)
                continue
            via = wires.get("via", {}).get((name, conn))
            if via:                                  # some outputs share their line with another source
                for src, tgt, n in via:
                    targets.setdefault(src, []).append((tgt, [n]))
                continue
            targets.setdefault(conn, []).append((target, nv))
        for conn, tgt, idx in p.get("links", []):
            if not (conn.startswith("[") and conn in p["irqs"]):    # a range drives one block
                targets.setdefault(conn, []).append((tgt, idx))
        in_range = {x for c in targets if c.startswith("[") for x in (_range_sources(c) or ())}
        for conn, ts in targets.items():
            if conn.startswith("["):
                tgt, idx = ts[0]
                line = f"{tgt}@[{', '.join(map(str, idx))}]"
            else:
                line = " | ".join(f"{tgt}@{n}" for tgt, idx in ts for n in idx)
            if conn in in_range:                 # an output a range already drives: a second entry, as Renode's
                later.setdefault(name, []).append(f"    {conn} -> {line}")   # files write pin links
                continue
            out.append(f"    -> {line}" if conn == "" else f"    {conn} -> {line}")
        out.append("")
    for name, lines in later.items():
        out += [f"{name}:"] + lines + [""]
    return "\n".join(out)


def _range_sources(conn: str):
    """The outputs a range connection names, one per target: [0-2] -> 0, 1, 2; [TriggerInterrupt,
    CommutationInterrupt] -> both names.  None for a plain connection."""
    if not conn.startswith("["):
        return None
    return [x for part in (p.strip() for p in conn[1:-1].split(","))
            for x in ([str(i) for i in _numbered(part)] if _numbered(part) else [part])]


def _wires(conn: str, nv: list):
    """(output, line) for each wire of a connection: a range's k-th output to its k-th line; a plain output
    to each of its lines (IRQ -> nvic@5 | nvic@6 is one output on two lines)."""
    srcs = _range_sources(conn)
    if srcs and len(srcs) == len(nv):
        return list(zip(srcs, nv))
    return [(conn, n) for n in nv]


def _combined(model: dict, target: str) -> dict:
    """NVIC lines that more than one output drives go through a CombinedInput (an OR), as Renode's own files
    do (stm32g0 nvicInput11: DMA1 channels 4-7 and DMA2): two outputs wired straight to one line would let
    either one lower it while the other is still high.  Each output gets its own input.  {"combiners":
    {name: (line, inputs)}, "via": {(block, conn): [(output, target, n)]}} for the connections that change."""
    drivers = {}                                 # line -> [(block, conn, output)]
    for name, p in sorted(model["peripherals"].items(), key=lambda t: t[1]["addr"]):
        for conn, nv in p["irqs"].items():
            for src, n in _wires(conn, nv):
                drivers.setdefault(n, []).append((name, conn, src))
    taken = set(model["peripherals"]) | set(model.get("reserved", ()))
    combiners, slot, shared = {}, {}, set()
    for n, ds in sorted(drivers.items()):
        uniq = list(dict.fromkeys(ds))
        if len(uniq) < 2:
            continue
        cname = f"nvicInput{n}"
        while cname in taken:
            cname += "_gen"
        taken.add(cname)
        combiners[cname] = (n, len(uniq))
        for i, d in enumerate(uniq):
            slot[(*d, n)] = (cname, i)
            shared.add(d[:2])
    via = {}
    for name, conn in shared:
        nv = model["peripherals"][name]["irqs"][conn]
        via[(name, conn)] = [(src, *slot.get((name, conn, src, n), (target, n))) for src, n in _wires(conn, nv)]
    return {"combiners": combiners, "via": via}


# ----------------------------------------------------------------------------- consistency
LITERALS = {"true", "false", "empty", "null", "none", "sysbus"}   # bare words naming no block ("@ none": unregistered)


def _blocks(text: str) -> list[list[str]]:
    """Top-level repl entries, each the header line and its indented lines (comments and 'using' lines alone;
    a multi-line '@ { ... }' registration, whose '}' may stand in the first column, is part of its entry)."""
    out, string, depth = [], False, 0
    for line in text.splitlines():
        if not string and depth <= 0 and line and not line[0].isspace():
            out.append([line])
            depth = 0
        elif out:
            out[-1].append(line)
        else:
            out.append([line])
        if not string:
            code = line.split("//")[0]
            depth += code.count("{") - code.count("}")
        string ^= line.count(MULTILINE) % 2 == 1
    return out


def prune_dangling(text: str, outside: set = frozenset()) -> tuple[str, list[str]]:
    """Drop what refers to a block the file does not declare (Renode rejects the whole file for one):
    an interrupt target or a property naming a missing block loses that line (or that target of a
    '|' list); a block registered on a missing parent goes.  outside: names declared elsewhere (a
    'using' parent).  Returns the text and a note per removal; repeats until nothing dangles."""
    notes = []
    while True:
        blocks = _blocks(text)
        declared = set(outside)
        for b in blocks:
            m = re.match(r"^(\w+)\s*:", b[0])
            if m:
                declared.add(m.group(1))
        known = declared | LITERALS
        out, changed = [], False
        for b in blocks:
            head = re.match(r"^(\w+)\s*:\s*(?:[\w.]+)?\s*@\s*(\w+)\b", b[0])
            if head and head.group(2) not in known:
                notes.append(f"{head.group(1)}: parent {head.group(2)} missing, block dropped")
                changed = True
                continue
            keep, string = [b[0]], b[0].count(MULTILINE) % 2 == 1
            for line in b[1:]:
                if string:
                    keep.append(line)
                    string ^= line.count(MULTILINE) % 2 == 1
                    continue
                s = line.split("//")[0].strip()
                arrow = re.match(r"^(\[[^\]]*\]|\w*)\s*->\s*(.*)$", s)
                prop = re.match(r"^(\w+)\s*:\s*([A-Za-z_]\w*)\s*$", s)
                if arrow:
                    targets = [t.strip() for t in arrow.group(2).split("|")]
                    good = [t for t in targets if t.split("@")[0].strip().partition("#")[0] in known]
                    if len(good) != len(targets):
                        notes.append(f"{b[0].split(':')[0]}: {arrow.group(1) or 'IRQ'} -> "
                                     f"{', '.join(t for t in targets if t not in good)} missing")
                        changed = True
                        if not good:
                            continue
                        indent = line[: len(line) - len(line.lstrip())]
                        line = f"{indent}{arrow.group(1) + ' ' if arrow.group(1) else ''}-> {' | '.join(good)}"
                elif plist := re.match(r"^(\s*)(\w+)\s*:\s*\[([A-Za-z_][\w\s,]*)\]\s*$", line.split("//")[0]):
                    names = [n.strip() for n in plist.group(3).split(",") if n.strip()]
                    good = [n for n in names if n in known]
                    if len(good) != len(names):
                        notes.append(f"{b[0].split(':')[0]}: {plist.group(2)} -> "
                                     f"{', '.join(n for n in names if n not in good)} missing")
                        changed = True
                        if not good:
                            continue
                        line = f"{plist.group(1)}{plist.group(2)}: [{', '.join(good)}]"
                elif prop and prop.group(2) not in known:
                    notes.append(f"{b[0].split(':')[0]}: {prop.group(1)} -> {prop.group(2)} missing")
                    changed = True
                    continue
                string ^= line.count(MULTILINE) % 2 == 1
                keep.append(line)
            out.append(keep)
        text = "\n".join(l for b in out for l in b)
        if not changed:
            return text + ("\n" if text and not text.endswith("\n") else ""), notes


def rename(model: dict, mapping: dict) -> None:
    """Rename generated blocks in place (old -> new), and every property and link that names them."""
    gen = model["peripherals"]
    mapping = {o: n for o, n in mapping.items() if o in gen}
    targets = set(mapping.values())
    for n in gen:                               # an unrenamed block already called a new name steps aside
        if n in targets and n not in mapping:
            k = 1
            while f"{n}_{k}" in gen or f"{n}_{k}" in targets:
                k += 1
            mapping[n] = f"{n}_{k}"
    model["peripherals"] = gen = {mapping.get(n, n): g for n, g in gen.items()}
    for g in gen.values():
        g["props"] = {k: mapping.get(v, v) if isinstance(v, str) else v for k, v in g["props"].items()}
        g["links"] = [(c, mapping.get(t.partition("#")[0], t.partition("#")[0]) + t.partition("#")[1]
                       + t.partition("#")[2], ix) for c, t, ix in g.get("links", [])]
