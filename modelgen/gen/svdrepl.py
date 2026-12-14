"""Readers for Renode platform files (.repl) and CMSIS SVD register maps, plus the SVD -> Renode
chip-model generator: each SVD peripheral is matched to the most similar known peripheral (same
register layout = same hardware block) among chips Renode already models, which gives its Renode
type, name pattern, constructor properties and interrupt wiring."""
from __future__ import annotations

import gzip
import re
import xml.etree.ElementTree as ET
from pathlib import Path

MIN_SIMILARITY = 0.5          # register-name Jaccard below this: no known block matches
CORE_PRIVATE = 0xE0000000     # NVIC, SysTick, SCB, debug: written with the core, not from the SVD
MULTILINE = "'''"             # repl multi-line string delimiter (Python peripheral scripts)
CORE_BLOCKS = ("nvic", "cpu") # names the core part of every generated model provides
MIN_VENDOR_PREFIX = 3         # a library class is the chip's own when its vendor token shares this much with the device
MIN_CLASS_SIMILARITY = 0.1    # a library class whose examples share this much with a block is its kind of block


# ----------------------------------------------------------------------------- .repl
def _num(s: str) -> int:
    """repl numbers: 0x40, 040 (decimal; Renode reads a leading zero as decimal), 64, 0x4000_1400."""
    s = s.replace("_", "")
    return int(s, 16) if s.lower().startswith("0x") else int(s, 10)


NUM = r"0x[0-9A-Fa-f][0-9A-Fa-f_]*|\d[\d_]*"     # a repl number, '_' digit separators allowed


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


def read_repl(path: Path, seen=None) -> dict:
    """{name: {"type", "addr", "size", "props": {k: v}, "irqs": {conn: [nvic lines]}, "lines": [...]}}
    for peripherals on sysbus; 'using' files are followed (later entries update earlier ones)."""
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
            for k, v in read_repl(inc, seen).items():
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
                mm = re.match(r"(\w+)@(?:(0x[0-9A-Fa-f_]+|\d[\d_]*)|\[([\dA-Fa-fx_\-, ]+)\])$", t.strip())
                if not mm:
                    continue
                idx = [_num(mm.group(2))] if mm.group(2) else _expand(mm.group(3))
                if mm.group(1) == "nvic":
                    nv += idx
                else:                                   # wired to another block: gpioPortA [0-15] -> exti@[0-15]
                    cur.setdefault("links", []).append((conn, mm.group(1), idx))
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


def read_svd(path: Path) -> dict:
    """{"name", "cpu": {name, fpu, nvicPrioBits}, "peripherals": {NAME: {base, size, group, regs, irqs: {name: n}}}}."""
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

    def arrays(p):
        """Register array name -> element count: TIMER EVENTS_COMPARE[%s] -> 6."""
        return {re.sub(r"\[%s\]|%s", "", _t(r, "name")).upper(): _int(_t(r, "dim"))
                for r in own(p).iter() if r.tag in ("register", "cluster") and _t(r, "dim") and _t(r, "name")}

    out = {}
    for name, p in raw.items():
        base = _t(p, "baseAddress")
        if base is None:
            continue
        regs = [re.sub(r"\d+", "#", r.upper()) for r in regs_of(p)]
        out[name] = {"base": _int(base), "size": size_of(p), "group": field(p, "groupName"), "desc": field(p, "description"),
                     "regs": frozenset(regs), "irqs": {_t(i, "name"): _int(_t(i, "value")) for i in p.iter("interrupt")},
                     "alt": _t(p, "alternatePeripheral"), "window": window(p), "arrays": arrays(p)}
    return {"name": _t(root, "name"), "cpu": cpu_d, "peripherals": out}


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


def learn(pairs) -> list[dict]:
    """Known peripherals from (repl path, svd path) pairs, matched by base address."""
    known = []
    for repl, svd in pairs:
        R, S = read_repl(repl), read_svd(svd)
        by_addr = {}
        for n, p in S["peripherals"].items():
            by_addr.setdefault(p["base"], []).append((n, p))
        for rn, e in R.items():
            if e.get("addr") is None or e.get("type") is None or e["addr"] not in by_addr:
                continue
            sn, sp = _svd_twin(by_addr[e["addr"]], rn)
            stem, idx = _stem(sn)
            prefix = rn[: len(rn) - len(idx)] if idx and rn.upper().endswith(idx) else None
            conns, ranges = {}, {}
            for conn, nv in e["irqs"].items():
                if conn.startswith("["):                   # [0-3] -> nvic@[5, 5, 6, 6]: one target per source
                    ranges[conn] = [(v, next((k for k, x in sp["irqs"].items() if x == v), None)) for v in nv]
                    continue
                for v in nv:
                    iname = next((k for k, x in sp["irqs"].items() if x == v), None)
                    if iname:
                        conns[_irq_role(iname, sn)] = conn
            known.append({"chip": Path(repl).stem, "svd_name": sn, "stem": stem, "regs": sp["regs"], "type": e["type"],
                          "prefix": prefix, "renode_name": rn, "props": e["props"], "conns": conns, "ranges": ranges,
                          "refprops": sorted(k for k, v in e["props"].items() if v in R),
                          "links": [(c, _stem(_svd_twin(by_addr[R[tn]["addr"]], tn)[0])[0], idx)
                                    for c, tn, idx in e.get("links", [])
                                    if tn in R and R[tn].get("addr") in by_addr],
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


def _jaccard(a, b) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


def nearest(known, stem, regs, name=None):
    """Most similar known block; among equals the same instance (AGT1 for AGT1: its own wiring)."""
    best, key = None, (0.0, False)
    for k in known:
        s = _jaccard(regs, k["regs"]) + (0.01 if k["stem"] == stem else 0.0)
        kk = (s, k["svd_name"] == name)
        if kk > key:
            best, key = k, kk
    score = key[0]
    return (best, score) if best is not None and score >= MIN_SIMILARITY else (None, score)


# ----------------------------------------------------------------------------- generating
CORES = {"CM0": "cortex-m0", "CM0PLUS": "cortex-m0+", "CM0+": "cortex-m0+", "CM3": "cortex-m3", "CM4": "cortex-m4",
         "CM7": "cortex-m7", "CM33": "cortex-m33", "CM23": "cortex-m23", "CM55": "cortex-m55"}


def _alnum(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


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
    """WDT abbreviates WATCHDOG: same first letter, and every letter of the short word is in the long one."""
    if len(short) < 2 or not long or short[0] != long[0]:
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


def from_library(device, stem, group, vocab, catalogue, desc=None, regs=frozenset(), known=(), idx=""):
    """The chip's own Renode class for a block no example shows, and the word to name it by (or None):
    the class's block word for an instance of the same kind (UARTE1 -> uart for NRF52840_UART).
    Vendor token: one the device name spells out whole (NRF in NRF52840) beats one that only shares a run
    with it (NRF54L), then the longer.  Then a block word naming the SVD block (TIMER -> NRF52840_Timer;
    TC for TC0: short, but the very name), the right kind (namespace), a class whose examples look somewhat
    like this block, the closer block word.  A class that matches only by kind is taken only when it is the
    vendor's one such class.  Failing all, a class named by the description's initials (licensed IP:
    Gigabit Ethernet MAC -> CadenceGEM)."""
    kinds = set(vocab.get(stem, {})) | set(vocab.get((group or "").upper(), {}))
    dev, scored = _alnum(device), []
    for c in catalogue:
        ns, _, typ = c.rpartition(".")
        vendor, _, block = typ.partition("_")
        v = _alnum(vendor)
        p = _common(v, dev)
        if p < MIN_VENDOR_PREFIX:
            continue
        b = _alnum(block)
        word = _block_word(b, stem, group)
        named = word >= MIN_VENDOR_PREFIX or (bool(b) and b in (_alnum(stem), _alnum(group)))
        kind = ns in kinds or max(_prefix(_alnum(stem), _alnum(ns)), _prefix(_alnum(group), _alnum(ns))) >= MIN_VENDOR_PREFIX
        if not kind and not named:
            continue
        like = any(_jaccard(regs, x["regs"]) >= MIN_CLASS_SIMILARITY for x in known if x["type"] == c)
        same = idx and max(_prefix(b, _alnum(stem)), _prefix(b, _alnum(group))) >= MIN_VENDOR_PREFIX
        scored.append(((v in dev, p), named, kind, like, word, -len(b), c, ns, block.lower() if same else None))
    if scored:
        best = max(scored)
        rivals = [x for x in scored if x[:4] == best[:4] and x[7] == best[7]]
        if best[1] or len(rivals) == 1:          # kind only: ambiguous when the vendor has several such classes
            return best[6], best[8]
        return None, None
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


def _conn(k, role, known, catalogue):
    """Which output of the Renode class drives this interrupt: the matched example's choice, then any example
    of the class, then the output named like the role (EV -> EventInterrupt), then IRQ or the only output.
    Never an output the class does not have (Renode rejects the file)."""
    outs = catalogue[k["type"]]["outputs"] if isinstance(catalogue, dict) and k["type"] in catalogue else None
    ok = (lambda c: True) if outs is None else (lambda c: c in outs or (c == "" and len(outs) == 1))
    for src in [k] + [x for x in known if x["type"] == k["type"] and x is not k]:
        c = src["conns"].get(role)
        if c is not None and ok(c):
            return c
    if outs is None:
        return "IRQ"
    r = _alnum(role)
    fit = sorted((o for o in outs if len(r) >= 2 and _prefix(r, _alnum(o)) >= 2), key=lambda o: -_prefix(r, _alnum(o)))
    if fit:
        return fit[0]
    if "IRQ" in outs:
        return "IRQ"
    return outs[0] if len(outs) == 1 else None


def _constructible(g, catalogue):
    """Some constructor of the class gets every required argument from the block's properties."""
    if not isinstance(catalogue, dict) or g["type"] not in catalogue or not catalogue[g["type"]]["ctors"]:
        return True                              # not in the library read: cannot judge, keep
    return any(all(p in g["props"] for p, req in ctor if req) for ctor in catalogue[g["type"]]["ctors"])


ENUMS: dict = {}                 # enum -> members, set by the caller from Renode's assemblies


def _enum_for(value, device):
    """STM32Series.F4 for an STM32F091 -> STM32Series.F0: the member the device name spells out."""
    enum, _, member = value.partition(".")
    members = ENUMS.get(enum)
    if not members or not member:
        return value
    dev = _alnum(device)
    named = [m for m in members if len(_alnum(m)) >= 2 and _alnum(m) in dev]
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


def _props_for(k, known, device):
    """Constructor properties: a value that differs between chips using this class comes from the chip
    whose name is closest to this device (series: F0 for an STM32F0, not the F7 the registers matched)."""
    props = dict(k["props"])
    same = [x for x in known if x["type"] == k["type"]]
    dev = _alnum(device)
    for prop in list(props):
        values = {x["props"].get(prop) for x in same if prop in x["props"]}
        if len(values) > 1:
            best = max((x for x in same if prop in x["props"]), key=lambda x: (_common(_alnum(x["chip"]), dev), x is k))
            props[prop] = best["props"][prop]
    return {p: _enum_for(v, device) for p, v in props.items()}


def _line_groups(irqs, stem):
    """Input line -> interrupt, from names that say which lines share it: EXTI0_1 -> 0, 1; EXTI4_15 -> 4..15;
    EXTI9_5 -> 5..9; EXTI3 -> 3."""
    out = {}
    for name, v in irqs.items():
        m = re.fullmatch(re.escape(stem) + r"(\d+)(?:_(\d+))?", name.upper())
        if m:
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            for i in range(min(a, b), max(a, b) + 1):
                out[i] = v
    return out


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


def _range_targets(pattern, irqs, pname):
    """Carry a learned source->line pattern over to this chip: by interrupt role, or else by order
    (the k-th distinct line there is the k-th lowest interrupt here).  None when neither fits."""
    by_role = {_irq_role(n, pname): v for n, v in irqs.items()}
    roles = [r for _, r in pattern]
    if all(r is not None for r in roles):
        got = [by_role.get(_irq_role(r, pname)) for r in roles]
        if all(g is not None for g in got):
            return got
    distinct = sorted({v for v, _ in pattern})
    mine = sorted(set(irqs.values()))
    if len(distinct) == len(mine):
        m = dict(zip(distinct, mine))
        return [m[v] for v, _ in pattern]
    return None


def outside_svd(repl: dict, svd: dict) -> set:
    """Names of a platform's blocks no SVD address block covers (memories, core): the platform's own,
    not the generator's to rename or replace."""
    spans = [(p["base"], p["base"] + (p["size"] or 1)) for p in svd["peripherals"].values()]
    return {n for n, e in repl.items()
            if e.get("addr") is None or e["addr"] >= CORE_PRIVATE or not any(lo <= e["addr"] < hi for lo, hi in spans)}


def generate(svd_path, known, catalogue=(), reserved=()) -> tuple[dict, list[str]]:
    """{renode name: {"type", "addr", "size", "props", "irqs": {conn: [n]}, "from"}}, and the SVD
    peripherals with no known block (left out: Renode treats their addresses as unimplemented).
    A block no example matches may still get the chip's own class from Renode's library (catalogue).
    reserved: names the rest of the platform declares (memories): peripherals do not take them, and a
    required constructor argument of that name is linked to them."""
    S = read_svd(svd_path)
    vocab = vocabulary(known)
    gen, missing, used = {}, [], set()
    for sn, sp in sorted(S["peripherals"].items(), key=lambda t: t[1]["base"]):
        if sp["base"] >= CORE_PRIVATE:
            continue
        stem, idx = _stem(sn)
        k, score, word = *nearest(known, stem, sp["regs"], sn), None
        if k is None:
            c, word = from_library(S["name"] or Path(svd_path).name.split(".")[0], stem, sp["group"], vocab,
                                   catalogue, sp.get("desc"), sp["regs"], known, idx)
            if c is None:
                missing.append(sn)
                continue
            k, score = {"type": c, "prefix": None, "props": {}, "conns": {}, "chip": "library", "renode_name": c}, 0.0
        name = _name(k, stem, idx, sn, word)
        if name in used or name in reserved:
            name = sn.lower()
        if name in used or name in reserved:
            name = f"{name}_{_alnum(k['type'].rpartition('.')[2]).lower()}"
        used.add(name)
        irqs, taken = {}, set()
        named = _line_groups(sp["irqs"], stem) if k.get("ranges") else {}
        for conn, src in _chunks(sorted(named)):
            irqs[conn] = [named[i] for i in src]
            taken |= set(irqs[conn])
        for conn, pattern in (k.get("ranges") or {}).items():
            numeric = re.fullmatch(r"[\d\-, ]+", conn[1:-1])
            if numeric and any(i in named for i in _expand(conn[1:-1])):
                continue                                 # the SVD names say where these lines go
            tg = _range_targets(pattern, sp["irqs"], sn)
            if tg:
                irqs[conn] = tg
                taken |= set(tg)
        for iname, v in sorted(sp["irqs"].items(), key=lambda t: t[1]):
            if v in taken:
                continue
            conn = _conn(k, _irq_role(iname, sn), known, catalogue)
            if conn is None:
                continue                                 # no output of this class fits: leave the line unwired
            irqs.setdefault(conn, []).append(v)
        gen[name] = {"type": k["type"], "addr": sp["base"], "size": sp["size"],
                     "props": _props_for(k, known, S["name"] or Path(svd_path).name),
                     "irqs": irqs, "from": f"{k['chip']}:{k['renode_name']} ({score:.2f})",
                     "refprops": k.get("refprops", []), "deps": k.get("deps", {}), "links": _links_for(k, known),
                     "stem": stem, "arrays": sp["arrays"], "alt": sp["alt"], "window": sp["window"]}
    spans = [(g["addr"], g["addr"] + (g["size"] or 1)) for g in gen.values()]
    for g in list(gen.values()):                 # a memory a block needs is placed where the example had it
        for dep, d in g.pop("deps", {}).items():
            a = g["addr"] + d["rel"]
            free = all(not (lo < a + (d["size"] or 1) and a < hi) for lo, hi in spans)
            if dep not in gen and free:
                gen[dep] = {"type": d["type"], "addr": a, "size": d["size"], "props": dict(d["props"]), "irqs": {},
                            "from": f"dependency of {g['type']}"}
                spans.append((a, a + (d["size"] or 1)))
    for g in gen.values():                       # a link to another block holds only if that block is here
        for prop in g.pop("refprops", ()):
            if g["props"].get(prop) not in gen:
                g["props"].pop(prop, None)
    for n, g in gen.items():                     # a required argument naming another block: link it when it exists
        for ctor in (catalogue.get(g["type"], {}).get("ctors", []) if isinstance(catalogue, dict) else []):
            for prm, req in ctor:
                if req and prm not in g["props"] and prm != n and (prm in gen or prm in CORE_BLOCKS or prm in reserved):
                    g["props"][prm] = prm
                elif req and prm not in g["props"] and _count(prm, g.get("arrays", {})):
                    g["props"][prm] = _count(prm, g["arrays"])
    by_stem = {}
    for n, g in gen.items():
        by_stem.setdefault(g.get("stem"), []).append(n)
    for g in gen.values():                       # wiring to another block, when this chip has exactly one such block
        outs = catalogue.get(g["type"], {}).get("outputs") if isinstance(catalogue, dict) else None
        wired = []
        for c, stem, idx in g.pop("links", []):
            tgt = by_stem.get(stem, [])
            if len(tgt) == 1 and (outs is None or c in outs or c.startswith("[") or (c == "" and len(outs) == 1)):
                wired.append((c, tgt[0], idx))
        g["links"] = wired
        if outs and len(outs) == 1:              # the default output is the only one: one name for it
            if "" in g["irqs"]:
                g["irqs"].setdefault(outs[0], []).extend(g["irqs"].pop(""))
            g["links"] = [(outs[0] if c == "" else c, tg, ix) for c, tg, ix in g["links"]]
    for name in [n for n, g in gen.items() if not _constructible(g, catalogue)]:
        missing.append(f"{name} ({gen.pop(name)['type']}: constructor arguments unknown)")
    for name in _alternates(gen):
        missing.append(f"{name} (alternate view of an address another block takes)")
        gen.pop(name)
    _windows(gen)
    for g in gen.values():
        for key in ("arrays", "alt", "window"):
            g.pop(key, None)
    return {"cpu": S["cpu"], "peripherals": gen}, missing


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


def _windows(gen):
    """Blocks at different bases whose SVD address blocks overlap (P0 0x50000000 +0x1000, P1 0x50000300):
    the address blocks cannot both be true, so each takes the window its registers occupy (P0 at +0x500)."""
    items = [(n, g) for n, g in gen.items() if g.get("size") and g.get("window")]
    clash = set()
    for i, (a, ga) in enumerate(items):
        for b, gb in items[i + 1:]:
            if ga["addr"] != gb["addr"] and ga["addr"] < gb["addr"] + gb["size"] and gb["addr"] < ga["addr"] + ga["size"]:
                clash |= {a, b}
    for n in clash:
        g = gen[n]
        lo, hi = g["window"]
        lo -= lo % REGISTER_WINDOW_ALIGN
        hi += -hi % REGISTER_WINDOW_ALIGN
        g["addr"], g["size"] = g["addr"] + lo, hi - lo


def write_repl(model: dict, path: Path) -> str:
    text = repl_text(model)
    Path(path).write_text(text, encoding="utf-8")
    return text


def repl_text(model: dict, core: bool = True) -> str:
    out = []
    cpu = model["cpu"]
    ctype = CORES.get((cpu.get("name") or "").upper().replace("_", ""), "cortex-m4")
    out += [] if not core else ["nvic: IRQControllers.NVIC @ sysbus 0xE000E000",
            f"    priorityMask: 0x{(0xFF << (8 - (cpu.get('prio') or 3))) & 0xFF:X}", "    IRQ -> cpu@0", "",
            "cpu: CPU.CortexM @ sysbus", f'    cpuType: "{ctype}"', "    nvic: nvic", ""]
    for name, p in sorted(model["peripherals"].items(), key=lambda t: t[1]["addr"]):
        at = f"<0x{p['addr']:08X}, +0x{p['size']:X}>" if p.get("size") else f"0x{p['addr']:08X}"
        out.append(f"{name}: {p['type']} @ sysbus {at}")
        out += [f"    {k}: {v}" for k, v in p["props"].items()]
        targets = {}
        for conn, nv in p["irqs"].items():
            targets.setdefault(conn, []).append(("nvic", nv))
        for conn, tgt, idx in p.get("links", []):
            if not (conn.startswith("[") and conn in p["irqs"]):    # a range drives one block
                targets.setdefault(conn, []).append((tgt, idx))
        for conn, ts in targets.items():
            if conn.startswith("["):
                tgt, idx = ts[0]
                line = f"{tgt}@[{', '.join(map(str, idx))}]"
            else:
                line = " | ".join(f"{tgt}@{n}" for tgt, idx in ts for n in idx)
            out.append(f"    -> {line}" if conn == "" else f"    {conn} -> {line}")
        out.append("")
    return "\n".join(out)


# ----------------------------------------------------------------------------- consistency
LITERALS = {"true", "false", "empty", "null", "sysbus"}   # bare words a repl value may be that name no block


def _blocks(text: str) -> list[list[str]]:
    """Top-level repl entries, each the header line and its indented lines (comments and 'using' lines alone)."""
    out, string = [], False
    for line in text.splitlines():
        if not string and line and not line[0].isspace():
            out.append([line])
        elif out:
            out[-1].append(line)
        else:
            out.append([line])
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
                    good = [t for t in targets if t.split("@")[0].strip() in known]
                    if len(good) != len(targets):
                        notes.append(f"{b[0].split(':')[0]}: {arrow.group(1) or 'IRQ'} -> "
                                     f"{', '.join(t for t in targets if t not in good)} missing")
                        changed = True
                        if not good:
                            continue
                        indent = line[: len(line) - len(line.lstrip())]
                        line = f"{indent}{arrow.group(1) + ' ' if arrow.group(1) else ''}-> {' | '.join(good)}"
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
        g["links"] = [(c, mapping.get(t, t), ix) for c, t, ix in g.get("links", [])]
