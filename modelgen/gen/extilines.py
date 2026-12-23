"""Peripheral -> EXTI line links from the reference manual's EXTI line table.

Renode's STM32 files wire some peripherals' interrupt outputs into the EXTI as well as the NVIC: the line the
chip's wakeup or event signal takes (H7 usart1: `IRQ -> exti@26`, RM0433 Table 150 "26 USART1 wakeup"; rtc:
`AlarmIRQ -> exti@17`, "17 RTC alarms"). On the F/L/G parts the RTC alarm reaches the NVIC only through its EXTI
line, so without the link the alarm interrupt never fires. Neither the SVD nor ST's stm32-data states these
lines; each reference manual does, in a table ("EXTI line connections", "EXTI Event input mapping": line, source,
type) or a list ("EXTI line 17 is connected to the RTC Alarm event").

The manual is the one ST's stm32-data names for the chip (`docs`, type reference_manual), as text under
dl/manuals/<document id>.txt (pdftotext -layout of st.com/resource/en/reference_manual/<id>.pdf; not committed).

Nothing here names a peripheral or a chip. From the examples (Renode's files, with their chips' manuals) it learns,
per (class, output), the role words the manual gives the line the output is wired to ("wakeup", "alarm",
"event interrupt"), when EXAMPLES different rows show it and no row of that role goes to another output of the
class. On a generated chip, each table row that names one of its blocks (by ST's name for the block's address)
with a learned role gets that link (a row that names the block alone, its only row, gets the class's one learned
output when it has one); the block's copied links into the EXTI stay where the table names the block
on that line, and give way where it does not, or where the table gives the line to another block of the chip
(G0's rtc -> exti@19, copied onto an L552, whose RM0438 gives line 19 to TAMP)."""
from __future__ import annotations

import json
import re
from functools import lru_cache

import stdata
from common import MODELGEN

MANUALS = MODELGEN / "dl" / "manuals"
EXAMPLES = 2
TITLE = re.compile(r"Table \d+\.\s+(EXTI lines? connections|EXTI [Ee]vent input mapping)")
ROW = re.compile(r"^\s{0,40}(\d{1,2})(?:\(\d\))?\s{2,}(\S.*?)(?:\s{2,}|$)")
BULLET = re.compile(r"EXTI line (\d+) is connected to (?:the )?(.+?)(?:\s*\(|$)")
QUIET = {"the", "internal", "event", "events", "output", "line", "interrupt", "interrupts", "signal", "global"}


def _norm(words: str) -> str:
    """Role words, compared loosely: lower case, wake-up = wakeup, alarms = alarm, filler words out."""
    w = re.sub(r"wake[\s-]?up", "wakeup", words.lower())
    w = re.sub(r"[^a-z0-9 ]", " ", w)
    out = []
    for t in w.split():
        t = t[:-1] if t.endswith("s") and len(t) > 3 and not t.endswith("ss") else t
        if t not in QUIET:
            out.append(t)
    return " ".join(out)


def parse(text: str) -> dict:
    """{line: source text} from a manual's EXTI table rows and its 'EXTI line N is connected to' sentences."""
    out = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if TITLE.search(lines[i]) and ". . ." not in lines[i]:   # a table, not its entry in the contents
            j = i + 1
            while j < len(lines) and j < i + 70:
                m = ROW.match(lines[j])
                if m:                             # the row's own line: a source that wraps is left short
                    out.setdefault(int(m.group(1)), m.group(2).strip())
                elif re.search(r"RM\d{4} Rev", lines[j]):
                    break
                j += 1
            i = j
            continue
        m = BULLET.search(lines[i])
        if m:
            out.setdefault(int(m.group(1)), m.group(2).strip())
        i += 1
    return out


@lru_cache(maxsize=None)
def manual_text(device: str) -> str:
    """The text of the reference manual of the ST parts an SVD's device name stands for: the one every part
    that lists one names; "" without one, or without its text under dl/manuals."""
    names = set()
    for f in stdata.chips(device):                # a part that lists no manual says nothing against the others
        rm = tuple(sorted(d["name"] for d in stdata._chip(f).get("docs", []) if d.get("type") == "reference_manual"))
        if rm:
            names.add(rm)
    if len(names) != 1 or len(next(iter(names))) != 1:
        return ""
    path = MANUALS / (next(iter(names))[0] + ".txt")
    return path.read_text(errors="replace") if path.exists() else ""


def manual_table(device: str) -> dict:
    """{line: source text} from the chip's reference manual's EXTI table (manual_text); {} without one."""
    text = manual_text(device)
    return parse(text) if text else {}


VECTOR_ROW = re.compile(r"0x0000[ _]?([0-9A-Fa-f]{4})\s*$")


def vector_says_exti(text: str, n: int):
    """Whether the manual's vector table row for NVIC line n names the EXTI ("PVD through EXTI line detection",
    H7's signal exti_rtc_al): the row is the line ending in its vector address 0x40 + 4n, with the description
    lines wrapped around it up to the next rows. None if the manual has no such row."""
    lines = text.splitlines()
    want = f"{0x40 + 4 * n:04X}"
    rows = [i for i, ln in enumerate(lines) if (m := VECTOR_ROW.search(ln)) and m.group(1).upper() == want]
    if not rows:
        return None
    is_row = lambda ln: bool(VECTOR_ROW.search(ln))
    for i in rows:
        part = [lines[i]]
        for step in (-1, 1):
            j = i + step
            while 0 <= j < len(lines) and abs(j - i) <= 2 and lines[j].strip() and not is_row(lines[j]):
                part.append(lines[j])
                j += step
        if "EXTI" in " ".join(part).upper():
            return True
    return False


def _names(device: str) -> dict:
    """{base address: ST's name for the block} over the parts, where they agree."""
    seen = {}
    _, core = stdata.device_pattern(device)
    for f in stdata.chips(device):
        for p in stdata._core(stdata._chip(f), core)["peripherals"]:
            if p.get("address") is not None:
                seen.setdefault(p["address"], set()).add(p["name"])
    return {a: next(iter(n)) for a, n in seen.items() if len(n) == 1}


def rows_for(device: str) -> dict:
    """{base address: [(line, role)]}: the table rows that name a block of this chip (its ST name as a word of the
    source text), with the rest of the text as the role."""
    table, names = manual_table(device), _names(device)
    out = {}
    for line, src in table.items():
        src = re.sub(r"\b([A-Z]{2,}) (\d)\b", r"\1\2", src)   # "USART 1 wakeup" (RM0367): the block's name
        words = re.findall(r"[A-Za-z0-9_]+", src)
        hits = [a for a, n in names.items() if n in words]
        if len(hits) == 1:
            n = names[hits[0]]
            out.setdefault(hits[0], []).append((line, _norm(re.sub(rf"\b{n}\b", " ", src))))
    return out


def _exti(R: dict, device: str):
    return next((n for n, e in R.items() if (_names(device).get(e.get("addr")) or "").startswith("EXTI")), None)


def learn(chips) -> dict:
    """chips: [(chip, SVD device name, read_repl result)]. {"roles": {(class, output): roles}, "agree", "seen"}:
    the roles shown by EXAMPLES rows, none of whose rows went to another output of the class; "agree": example
    links whose number is the table's line for the role (the EXTI numbers its inputs by line)."""
    by = {}
    agree = seen = 0
    for chip, device, R in chips:
        rows = rows_for(device)
        ex = _exti(R, device)
        if not rows or not ex:
            continue
        for e in R.values():
            mine = rows.get(e.get("addr"))
            if not mine:
                continue
            for c, tn, idx in e.get("links", []):
                if tn != ex:
                    continue
                for x in idx:
                    seen += 1
                    role = next((r for ln, r in mine if ln == x), None)
                    if role is not None:
                        agree += 1
                        by.setdefault((e["type"], role), {}).setdefault(c, set()).add((chip, x))
    counts = {}                                   # the constructor argument each EXTI class's examples count lines by
    for chip, device, R in chips:
        ex = _exti(R, device)
        if ex:
            counts.setdefault(R[ex]["type"], []).append(
                sorted(k for k in R[ex].get("props", {}) if k.startswith("numberOf")))
    counts = {c: ps[0][0] for c, ps in counts.items() if all(p == ps[0] and len(p) == 1 for p in ps)}
    roles = {}
    for (cls, role), outs in by.items():
        if len(outs) == 1:                        # one output of the class takes the role, in every example
            (c, shows), = outs.items()
            if len(shows) >= EXAMPLES:
                roles.setdefault((cls, c), set()).add(role)
    return {"roles": roles, "agree": agree, "seen": seen, "counts": counts}


_MODELS = {}


def model_for(known) -> dict:
    if id(known) not in _MODELS:
        import svdrepl as G
        chips = {}
        for k in known:
            if k.get("repl_path") and k.get("svd_path"):
                chips.setdefault(k["chip"], (k["repl_path"], k["svd_path"]))
        ex = [(c, G.read_svd(s)["name"] or "", G.read_repl(r)) for c, (r, s) in sorted(chips.items())]
        _MODELS[id(known)] = (known, learn(ex))
    return _MODELS[id(known)][1]


def links(gen: dict, device: str, model: dict) -> list:
    """Peripheral -> EXTI links for a generated chip from its manual's EXTI table, as the model learned them."""
    rows = rows_for(device)
    if not rows or not model["roles"]:
        return []
    names = _names(device)
    ex = next((n for n, g in gen.items() if (names.get(g.get("addr")) or "").startswith("EXTI")), None)
    if ex is None:
        return ["EXTI line links not written: no EXTI block"]
    made, gave, notes = 0, 0, []
    param = model.get("counts", {}).get(gen[ex]["type"])
    props = gen[ex].setdefault("props", {})
    table = manual_table(device)
    have = next((k for k in props if k.startswith("numberOf")), None)
    if param and table and (have is None or (have == param and param in gen[ex].get("copied", ())
                                             and int(props[param], 0) < max(table) + 1)):
        props[param] = str(max(table) + 1)        # the manual's highest line + 1 (= Renode's on 6 of 9 examples):
        gen[ex]["copied"] = [c for c in gen[ex].get("copied", []) if c != param]
        notes.append(f"{ex} {param}: {props[param]}, the reference manual's highest EXTI line + 1")   # none, or a
                                                  # copied count too small for the chip's lines (F0's 19, from F103)
    owner = {ln: a for a, rs in rows.items() for ln, _ in rs}   # the line the table gives to a block of this chip
    for n, g in gen.items():
        if n == ex:
            continue
        old = g.get("links", [])                  # a copied link into a line the table gives another block: gone
        keep = [l for l in old if l[1] != ex or not any(owner.get(x, g.get("addr")) != g.get("addr") for x in l[2])]
        gave += len(old) - len(keep)
        g["links"] = keep
        mine = rows.get(g.get("addr"))
        if not mine:
            continue
        outs = sorted(c for cls, c in model["roles"] if cls == g["type"])
        new = [(c, ex, [ln]) for (cls, c), roles in sorted(model["roles"].items()) if cls == g["type"]
               for ln, r in mine if r in roles]
        if not new and len(outs) == 1 and len(mine) == 1 and mine[0][1] == "":
            new = [(outs[0], ex, [mine[0][0]])]   # the table names the block alone ("LPTIM1"): its class's one output
        if not new:
            continue
        old = g.get("links", [])                  # a copied link the table backs (a line it names for this block)
        lines = {ln for ln, _ in mine}            # stays; one to a line it gives another block gives way
        keep = [l for l in old if l[1] != ex or set(l[2]) <= lines]
        named = set(g.get("irqs", {})) | {l[0] for l in keep}
        new = [("IRQ" if c == "" and "IRQ" in named else c, t, i) for c, t, i in new]   # Renode's unnamed output is IRQ
        new = [l for l in new if l not in keep]
        gave += len(old) - len(keep)
        g["links"] = keep + new
        made += len(new)
    return notes + [f"EXTI line links: {made} from the reference manual's EXTI table (roles per output learned from the "
            f"examples); {gave} copied links into the EXTI gave way"] * bool(made or gave)


PENDING = re.compile(r"(?:CPU|C\d)?R?PR1?")   # the EXTI's pending register for lines 0-31: PR, PR1, RPR1, CPUPR1


def pending_lines(svd_path, base: int) -> set:
    """The EXTI lines 0-31 with a pending bit, from the SVD's pending register at the block at `base`: each
    field's bits (PR17, PIF17, RPIF17, or one PR field over bits 0-23). A line with one latches in the EXTI
    ("configurable": the RTC alarm on F/L/G parts); a line without one does not ("direct": a USART's wakeup,
    whose interrupt reaches the NVIC by itself). The manuals' type columns agree wherever they have one
    (RM0444, RM0438, RM0367, RM0433)."""
    import xml.etree.ElementTree as ET
    root = ET.parse(svd_path).getroot()
    periph = {p.findtext("name"): p for p in root.iter("peripheral")}
    for p in periph.values():
        try:
            if int(p.findtext("baseAddress") or "x", 0) != base:
                continue
        except ValueError:
            continue
        src = periph.get(p.get("derivedFrom")) if p.get("derivedFrom") else p
        for r in (src.iter("register") if src is not None else ()):
            if not PENDING.fullmatch((r.findtext("name") or "").upper()):
                continue
            out = set()
            for f in r.iter("field"):
                off, width = f.findtext("bitOffset"), f.findtext("bitWidth")
                if off is None and f.findtext("bitRange"):
                    hi, lo = re.findall(r"\d+", f.findtext("bitRange"))[:2]
                    off, width = lo, int(hi) - int(lo) + 1
                if off is not None:
                    out |= set(range(int(off, 0) if isinstance(off, str) else off,
                                     (int(off, 0) if isinstance(off, str) else off) + int(width or 1)))
            return out
    return set()


def route(gen: dict, device: str, svd_path) -> list:
    """An output linked into a line that latches in the EXTI (pending_lines) reaches the NVIC through it, as on
    the chip: its NVIC line moves to the EXTI's output for that line (RTC AlarmIRQ -> exti@17, and exti 17 ->
    nvic@41, not AlarmIRQ -> nvic@41 beside it), when the manual's vector table row for that NVIC line names the
    EXTI (vector_says_exti); a line the table does not tie to the EXTI is left as it was, and said so. Then the EXTI's mask and pending bit act on it, and no NVIC line
    has two drivers. Direct lines keep the block's own NVIC link (the EXTI line only wakes the chip)."""
    names = _names(device)
    ex = next((n for n, g in gen.items() if (names.get(g.get("addr")) or "").startswith("EXTI")), None)
    if ex is None:
        return []
    latch = pending_lines(svd_path, gen[ex]["addr"])
    have = {i for c in gen[ex].get("irqs", {}) for i in (_numbers_of(c) or [])}
    moved, kept = [], []
    text = manual_text(device)
    for n, g in gen.items():
        if n == ex:
            continue
        for c, t, idx in g.get("links", []):
            if t != ex or len(idx) != 1 or idx[0] not in latch or idx[0] in have:
                continue
            nv = g.get("irqs", {}).get(c)
            if not nv or len(nv) != 1:            # no NVIC line of its own, or several: nothing sure to move
                continue
            says = vector_says_exti(text, nv[0]) if text else None
            if not says:                          # the vector table must name the EXTI on that line (L0's pwr,
                kept.append(f"{n}.{c} (nvic@{nv[0]}: " + (  # wired to I2C3's 21, is not moved there)
                    "no manual text" if says is None and not text else
                    "no vector table row" if says is None else "its vector table row names no EXTI") + ")")
                continue
            gen[ex].setdefault("irqs", {})[str(idx[0])] = list(nv)
            del g["irqs"][c]
            have.add(idx[0])
            moved.append(f"{n}.{c} -> exti@{idx[0]} -> nvic@{nv[0]}")
    return ([f"through the EXTI (lines with a pending bit in the SVD, the vector table naming the EXTI): "
             f"{', '.join(moved)}"] if moved else []) + \
           ([f"not moved behind the EXTI: {', '.join(kept)}"] if kept else [])


def _numbers_of(conn: str):
    """'[0-15]' -> 0..15, '17' -> [17]; None for a named output."""
    body = conn[1:-1] if conn.startswith("[") else conn
    out = []
    for part in body.split(","):
        a, _, b = part.strip().partition("-")
        if not a.strip().isdigit() or (b and not b.strip().isdigit()):
            return None
        out += range(int(a), int(b or a) + 1)
    return out
