"""Datasheet tables -> a first draft of a register table (renode_stub's format), each register with
the page it was read from.

Input: tables as pdf_tables.read gives them ({page, caption, rows, bbox, cells}); any other source
that yields rows the same way plugs in unchanged. How datasheets word their tables (header phrases,
access words, bit-layout rows) is data, in data/register_vocab.json. Two kinds of table are read:
- register_map: a row per register, with an address column (hex, or pointer bits P1 P0) and a name,
  reset or MSB/LSB column. Gives name, offset, reset, access, width.
- bit_layout: a row of bit numbers (D15..D0, 15..0, "bit 15 bit 8") or, under a caption naming a
  register, one row of 8 or 16 names; with an access row (R/W-0 ...) if there is one. Gives the
  fields of the register its caption names (by name or address); also the width.
The draft is a start for whoever writes the table: it leaves bus, address and anything said only in
prose to them, and is wrong wherever the datasheet's layout is one the vocabulary does not cover.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

VOCAB = Path(__file__).parents[1] / "data" / "register_vocab.json"
REGISTER_MAP, BIT_LAYOUT = "register_map", "bit_layout"
BITS_PER_BYTE = 8
DEFAULT_WIDTH = 8
DEFAULT_ACCESS = "rw"
MIN_NAME = 3                  # a register name shorter than this is not looked for in a caption
MAX_SUBHEADER_CELL = 8        # a second header row holds only short labels (HEX, BINARY, B2)
LAYOUT_WIDTHS = (8, 16)       # cells in a caption-only layout row (no bit numbers)
SUBSCRIPT_MAX = 5             # a line this short under a cell's text is its subscript
DATA_FIELD = "DATA"           # name of a run of plain data bits (MSB, Bit 6, 2^-1 C, ...)
CAPTION_SEP = " / "           # between a caption's lines (pdf_tables)


@lru_cache(maxsize=None)
def vocab(path: str = str(VOCAB)) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _rx(v: dict, key: str):
    return re.compile(v[key], re.I)


def _low(s) -> str:
    return " ".join(str(s or "").lower().split())


def lines_of(cell, bit_tail: bool = False) -> tuple[str, list[str]]:
    """A cell's text with its lines joined (a short line is a subscript: T / HYST -> THYST), and,
    with bit_tail, the single 0 / 1 / x lines under it split off (a layout cell's reset bit: OS / 0)."""
    lines = [ln.strip() for ln in str(cell or "").splitlines() if ln.strip()]
    tail = []
    while bit_tail and len(lines) > 1 and re.fullmatch(r"[01xX]", lines[-1]):
        tail.insert(0, lines.pop())
    text = lines[0] if lines else ""
    for ln in lines[1:]:
        text += ln if len(ln) <= SUBSCRIPT_MAX else " " + ln
    return text, tail


def norm(s) -> str:
    """Upper-case letters and digits only: how names are compared."""
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


# ----------------------------------------------------------------------------- headers and roles
def header(rows: list, v: dict | None = None) -> tuple[list[str], int]:
    """Column labels (a merged header cell's label carried right, a sub-header row appended) and how
    many rows they took. A second row is a sub-header when it holds only short labels under a header
    with gaps (HEX, BINARY), or when appending it gives the columns more roles (POINTER ADDRESS over
    HEX, then REGISTER NAME, TYPE under empty cells)."""
    v = v or vocab()
    if not rows:
        return [], 0
    labels, last = [], ""
    for c in rows[0]:
        last = c if c is not None else last
        labels.append(_low(str(last).replace("\n", " ")))
    n = 1
    if len(rows) > 1:
        sub = rows[1]
        short = all(len(c or "") <= MAX_SUBHEADER_CELL for c in sub)
        both = [f"{a} {_low(b)}".strip() for a, b in zip(labels, sub)]
        if (short and any(not c for c in sub) and any(c for c in sub)) or _role_count(both, v) > _role_count(labels, v):
            labels, n = both, 2
    return labels, n


def _role_count(labels, v) -> int:
    r = roles(labels, v)
    return len(r) - 1 + bool(r["offset_bits"])


def roles(labels: list[str], v: dict) -> dict:
    """{role: column}: each column is read by the longest header phrase it holds (Register address
    is an address, not a register name); of the columns read as one role, the one whose phrase comes
    first in that role's list takes it (ACRONYM before REGISTER NAME), then the leftmost. 'offset_bits':
    pointer-bit columns (P1 P0, B2 B1 B0)."""
    phrases = sorted(((p, r, k) for r, ps in v["roles"].items() for k, p in enumerate(ps)), key=lambda pr: -len(pr[0]))
    best = []
    for lab in labels:
        hit = next(((k, r) for p, r, k in phrases if re.search(r"(?<![a-z])" + re.escape(p) + r"(?![a-z])", lab)), None)
        best.append(hit)
    out: dict = {}
    for col in sorted((c for c in range(len(labels)) if best[c]), key=lambda c: (best[c][0], c)):
        out.setdefault(best[col][1], col)
    bits = _rx(v, "offset_bit_column")
    out["offset_bits"] = [i for i, lab in enumerate(labels) if bits.match(lab.split()[-1] if lab else "")]
    return out


def classify(table: dict, v: dict | None = None) -> str | None:
    """register_map, bit_layout or None (a table of anything else)."""
    v = v or vocab()
    labels, _ = header(table["rows"], v)
    r = roles(labels, v)
    if ("offset" in r or r["offset_bits"]) and any(k in r for k in ("name", "reset", "byte")) and len(table["rows"]) > 1:
        return REGISTER_MAP
    return BIT_LAYOUT if _layout_rows(table, v) else None


# ----------------------------------------------------------------------------- values
def access_of(text, v: dict) -> str | None:
    """The access type a cell's words name, or None."""
    t = re.sub(r" ?/ ?", "/", _low(text)).strip("() ")
    for acc, words in v["access"].items():
        if t in words:
            return acc
    for inner in re.findall(r"\(([^)]*)\)", _low(text)):
        a = access_of(inner, v)
        if a:
            return a
    return None


def value_of(text, v: dict) -> tuple[int | None, int | None]:
    """(value, width in bits) of a reset cell: binary 0011 1001, hex 399F / 0x00 / 8000h, all-x
    (unknown, its width still counted: xxxx xxxx, xxxxh), or (None, None). A footnote mark is dropped,
    and of alternatives (2260 or 2261) the first is read."""
    t = _rx(v, "alternative").split(_rx(v, "footnote").sub("", str(text or "")))[0]
    t = re.sub(r"\s+", "", t)
    if re.fullmatch(r"[0-9A-Fa-f]*[xX][0-9A-Fa-fxX]*h", t):
        return None, 4 * (len(t) - 1)
    if not t or (_rx(v, "unknown_value").match(t) and not re.fullmatch(r"[xX]{8,}", t)):
        return None, None
    if re.fullmatch(r"[01xX]{8,}", t):
        return (None if "x" in t.lower() else int(t, 2)), len(t)
    m = re.fullmatch(r"(?:0x)?([0-9A-Fa-f]+)h?", t)
    if m:
        return int(m.group(1), 16), 4 * len(m.group(1))
    return None, None


def clean_name(text, v: dict, bit_tail: bool = False) -> str:
    s = re.sub(r"\([^)]*\)", " ", lines_of(text, bit_tail)[0])
    s = _rx(v, "name_noise").sub(" ", s)
    return " ".join(s.split())


def _bytes(width: int | None) -> int | None:
    return width and -(-width // BITS_PER_BYTE) * BITS_PER_BYTE


# ----------------------------------------------------------------------------- register maps
def map_registers(table: dict, v: dict | None = None) -> list[dict]:
    """The registers a register_map table lists: {name, offset, width_bits, reset, access, page}."""
    v = v or vocab()
    labels, n = header(table["rows"], v)
    r = roles(labels, v)
    skip = _rx(v, "skip_row")
    out: dict = {}
    last = None
    for row in table["rows"][n:]:
        cell = lambda role: row[r[role]] if role in r and r[role] < len(row) else None  # noqa: E731
        name = cell("name") or ""
        if skip.search(name or ""):
            last = None
            continue
        off = None
        if "offset" in r and cell("offset"):
            m = re.fullmatch(r"(?:0x)?([0-9A-Fa-f]{1,4})h?", re.sub(r"\s", "", cell("offset")))
            off = int(m.group(1), 16) if m else None
        elif r["offset_bits"] and all(row[i] in ("0", "1") for i in r["offset_bits"]):
            off = int("".join(row[i] for i in r["offset_bits"]), 2)
        if off is None:
            if last is not None and "byte" in r and cell("byte"):      # MSB / LSB rows of one register
                last["width_bits"] = (last["width_bits"] or 0) + BITS_PER_BYTE
            continue
        reset, width = value_of(cell("reset"), v)
        reg = {"name": clean_name(name, v) or f"R{off:02X}", "offset": off, "width_bits": _bytes(width),
               "reset": reset or 0, "access": access_of(cell("access"), v) or access_of(name, v),
               "page": table["page"]}
        if reg["access"] is None:
            reg["access"], reg["_access_default"] = DEFAULT_ACCESS, True
        if "byte" in r and cell("byte"):
            reg["width_bits"] = BITS_PER_BYTE
        out.setdefault(off, reg)
        last = reg if out[off] is reg else None
    return list(out.values())


# ----------------------------------------------------------------------------- bit layouts
def _bit_of(cell, v) -> int | None:
    """The bit a cell numbers (D15, D15(1), bit 7, 3), or None."""
    m = _rx(v, "bit_label").match(_low(_rx(v, "footnote").sub("", str(cell or ""))))
    return int(m.group(1)) if m else None


def _labelled(row, v) -> bool:
    """The row starts with a label cell (BIT #, BIT NAME, POR VALUE)."""
    return bool(row) and bool(_rx(v, "layout_label").match(_low(row[0])))


def _bit_row(row, v):
    """(high bit, bit count) if the row numbers bits (after any label cell), else None."""
    texts = [_low(c) for c in row[_labelled(row, v):] if c]
    m = _rx(v, "bit_range_row").search(" ".join(texts))
    if m and len(texts) <= 2:
        hi, lo = int(m.group(1)), int(m.group(2))
        return (hi, hi - lo + 1) if hi > lo else None
    bits = [_bit_of(t, v) for t in texts]
    if len(bits) >= BITS_PER_BYTE and None not in bits and all(a - b == 1 for a, b in zip(bits, bits[1:])):
        return bits[0], len(bits)
    return None


def _reset_row(row, v):
    """The reset bits of a labelled row of them (POR VALUE 0 1 0 0 ...), else None."""
    bits = [c for c in row[1:] if c is not None]
    ok = row and _rx(v, "reset_row_label").match(_low(row[0])) and bits and all(c in ("0", "1") for c in bits)
    return [int(c) for c in bits] if ok else None


def _access_row(row, v):
    toks = " ".join(c for c in row if c).lower().split()
    pat = _rx(v, "bit_access_token")
    return toks if toks and all(pat.match(t) for t in toks) else None


def _layout_rows(table: dict, v: dict):
    """{names, bits, high, count, tokens} of a bit layout (row indexes of its names and bit numbers,
    access tokens or None), or None."""
    rows = table["rows"]
    bit = next(((i, b) for i, row in enumerate(rows) if (b := _bit_row(row, v))), None)
    acc = next(((i, a) for i, row in enumerate(rows) if (a := _access_row(row, v))), None)
    por = next(((i, r) for i, row in enumerate(rows) if (r := _reset_row(row, v))), None)
    used = {x[0] for x in (bit, acc, por) if x}
    names = next((i for i in range(len(rows)) if i not in used and any(rows[i])), None)
    if names is None:
        return None
    if bit:
        hi, count = bit[1]
    elif "register" in _low(table.get("caption")) and len(rows) == 1 and len(rows[0]) in LAYOUT_WIDTHS:
        hi, count = len(rows[0]) - 1, len(rows[0])
    else:
        return None
    tokens = acc[1] if acc and len(acc[1]) == count else None
    resets = por[1] if por and len(por[1]) == count else None
    return {"names": names, "bits": bit and bit[0], "high": hi, "count": count, "tokens": tokens, "resets": resets}


def _bit_columns(table, lay, v):
    """[(bit, x0, x1)]: where each bit sits, from the bit-number row's own cells, else the table's
    width (less a label column) shared evenly."""
    rows, cells = table["rows"], table.get("cells") or []
    hi, count = lay["high"], lay["count"]
    b = lay["bits"]
    if b is not None and b < len(cells):
        own = [(_bit_of(c, v), x[0], x[1]) for c, x in zip(rows[b], cells[b]) if x and _bit_of(c, v) is not None]
        if len(own) == count:
            return own
    row = rows[lay["names"]]
    xs = cells[lay["names"]] if lay["names"] < len(cells) else None
    x0 = xs[1][0] if xs and len(xs) > 1 and xs[1] and _labelled(row, v) else table["bbox"][0]
    w = (table["bbox"][2] - x0) / count
    return [(hi - k, x0 + k * w, x0 + (k + 1) * w) for k in range(count)]


def _spans(table, lay, v):
    """[(text, high bit, low bit)] of the names row: each cell holds the bits whose middle lies
    under it. Without cell positions, one cell per bit."""
    row, cells = table["rows"][lay["names"]], table.get("cells") or []
    xs = cells[lay["names"]] if lay["names"] < len(cells) and len(cells[lay["names"]]) == len(row) else None
    first = int(_labelled(row, v))
    one_per_bit = lay["bits"] is None and sum(c is not None for c in row[first:]) == lay["count"]
    if one_per_bit or xs is None or any(x is None for x, c in zip(xs, row) if c is not None) or "bbox" not in table:
        filled = [i for i in range(first, len(row)) if row[i] is not None or xs is None]
        if len(filled) != lay["count"]:
            return []
        return [(row[i], lay["high"] - k, lay["high"] - k) for k, i in enumerate(filled)]
    cols = _bit_columns(table, lay, v)
    out = []
    for i in range(first, len(row)):
        if row[i] is None:
            continue
        bits = [bit for bit, a, b in cols if xs[i][0] <= (a + b) / 2 < xs[i][1]]
        if bits:
            out.append((row[i], max(bits), min(bits)))
    return out


def _counts_down(a, b) -> bool:
    """BADC4 then BADC3, T11 then T10, I0.7 then I0.6: one field's bits numbered down."""
    ma, mb = (re.fullmatch(r"(.*?\D)[._]?(\d+)", k or "") for k in (a, b))
    return bool(ma and mb and ma.group(1) == mb.group(1) and int(ma.group(2)) == int(mb.group(2)) + 1)


def layout_fields(table: dict, v: dict | None = None) -> dict | None:
    """{high, count, fields: [{name, lsb, width, access?}], reset_bits?} of a bit_layout table."""
    v = v or vocab()
    lay = _layout_rows(table, v)
    if not lay:
        return None
    hi, count, tokens = lay["high"], lay["count"], lay["tokens"]
    reserved, data = _rx(v, "reserved_bit"), _rx(v, "data_bit")
    keyed, cell_resets = [], {}
    spans = _spans(table, lay, v)
    tails = all(lines_of(text, True)[1] for text, _, _ in spans if text)   # every cell: name over reset bit
    for text, h, lo in spans:
        t = clean_name(text, v, tails)
        tail = lines_of(text, True)[1] if tails else []
        if len(tail) == 1 and h == lo and tail[0] in "01":
            cell_resets[h] = int(tail[0])
        if reserved.match(_low(t)):
            continue
        key = DATA_FIELD if data.match(_low(t)) else norm(t)
        keyed.append((key, h, lo))
    fields, prev_key = [], None
    for key, h, lo in keyed:          # high to low
        prev = fields[-1] if fields else None
        if prev and prev["lsb"] == h + 1 and (key == prev_key or _counts_down(prev_key, key)):
            prev["lsb"], prev["width"] = lo, prev["width"] + h - lo + 1
            prev["name"] = re.sub(r"[._]?\d+$", "", key) if key != prev_key else prev["name"]
        else:
            fields.append({"name": key, "lsb": lo, "width": h - lo + 1})
        prev_key = key
    out = {"high": hi, "count": count, "fields": fields}
    if tokens:
        acc_of = lambda t: v["bit_access"][_rx(v, "bit_access_token").match(t).group(1)]  # noqa: E731
        bits = {hi - k: t for k, t in enumerate(tokens)}
        for f in fields:
            kinds = {acc_of(bits[b]) for b in range(f["lsb"], f["lsb"] + f["width"])} - {None}
            if len(kinds) == 1:
                f["access"] = kinds.pop()
        if all(t[-1] in "01" for t in tokens):
            out["reset_bits"] = sum(int(t[-1]) << (hi - k) for k, t in enumerate(tokens))
    elif lay["resets"]:
        out["reset_bits"] = sum(b << (hi - k) for k, b in enumerate(lay["resets"]))
    elif len(cell_resets) == count:
        out["reset_bits"] = sum(b << k for k, b in cell_resets.items())
    return out


def _owners(caption: str, regs: list[dict], v: dict) -> list[dict]:
    """Registers a layout's caption names: by the addresses in it (exact, and a caption may give
    several: TUPPER/TLOWER/TCRIT at 02h/03h/04h), else by the longest name in it."""
    offs = set()
    for m in _rx(v, "offset_in_caption").finditer(caption or ""):
        offs.add(int(m.group(1), 16) if m.group(1) else int(m.group(2).replace(" ", ""), 2))
    if at := [r for r in regs if r["offset"] in offs]:
        return at
    for line in reversed((caption or "").split(CAPTION_SEP)):
        cap = norm(line)
        named = [r for r in regs if len(norm(r["name"])) >= MIN_NAME and norm(r["name"]) in cap]
        if named:
            best = max(len(norm(r["name"])) for r in named)
            return [r for r in named if len(norm(r["name"])) == best]
    return []


# ----------------------------------------------------------------------------- the draft
def draft(tables: list[dict], v: dict | None = None) -> dict:
    """{registers: [...], tables: [{index, page, kind, registers}]} from all of a datasheet's tables:
    the registers of its register maps (of two maps giving an offset, the one whose columns have more
    roles wins, then the first: a register map over a table of programming steps), each with the
    fields, width and reset of the bit layout its caption names (the first layout per register)."""
    v = v or vocab()
    kinds = [classify(t, v) for t in tables]
    regs: dict = {}
    maps = [t for t, k in zip(tables, kinds) if k == REGISTER_MAP]
    for t in sorted(maps, key=lambda t: -_role_count(header(t["rows"], v)[0], v)):
        for r in map_registers(t, v):
            regs.setdefault(r["offset"], r)
    ordered = sorted(regs.values(), key=lambda r: r["offset"])
    report, laid, last = [], set(), None
    for i, (t, k) in enumerate(zip(tables, kinds)):
        if k is None:
            continue
        owners = []
        for part in (_halves(t, v) if k == BIT_LAYOUT else ()):
            if not (lay := layout_fields(part, v)):
                continue
            cap = t.get("caption", "")
            shift = _shift(lay, cap, v)
            mine = _owners(cap, ordered, v)
            if not mine and last and last[0] == t["page"] and lay["high"] == last[1]["high"] - last[1]["count"]:
                mine = last[2]             # the low half of a register split over two layouts
            mine = [r for r in mine if (r["offset"], shift, lay["high"]) not in laid]
            for r in mine:
                _apply(r, lay, shift)
                laid.add((r["offset"], shift, lay["high"]))
            last = (t["page"], lay, mine) if mine else None
            owners += [r for r in mine if r not in owners]
        report.append({"index": i, "page": t["page"], "kind": k, "registers": [r["name"] for r in owners]})
    for r in ordered:
        r["width_bits"] = r["width_bits"] or DEFAULT_WIDTH
        if r.get("fields"):
            r["fields"] = _join(r["fields"])
        kinds_ = {f["access"] for f in r.get("fields", [])}
        if r.pop("_access_default", False) and len(kinds_) == 1:
            r["access"] = kinds_.pop()
    return {"registers": ordered, "tables": report}


def _halves(table: dict, v: dict) -> list[dict]:
    """A layout that numbers its bits more than once (15..8 with names and access, then 7..0 with
    theirs) as one layout per bit-number row, each the rows from its bit row to the next."""
    rows, cells = table["rows"], table.get("cells") or []
    at = [i for i, row in enumerate(rows) if _bit_row(row, v)]
    if len(at) < 2:
        return [table]
    cuts = [0] + at[1:] + [len(rows)]
    return [dict(table, rows=rows[a:b], cells=cells[a:b]) for a, b in zip(cuts, cuts[1:])]


def _join(fields: list[dict]) -> list[dict]:
    """Fields high bit first, a field continued in the next layout (byte 1 / byte 2) made one: by its
    name, or by its last numbered bit (CONV over bits 9..8, then CONV0)."""
    out: list[dict] = []
    for f in sorted(fields, key=lambda f: -f["lsb"]):
        p = out[-1] if out else None
        same = p and p["name"] in (f["name"], re.sub(r"[._]?\d+$", "", f["name"]))
        if same and p["access"] == f["access"] and p["lsb"] == f["lsb"] + f["width"]:
            p["lsb"], p["width"] = f["lsb"], p["width"] + f["width"]
        else:
            out.append(dict(f))
    return out


def _shift(lay: dict, caption: str, v: dict) -> int:
    """A byte-wide layout captioned Byte 1 (of a two-byte register) holds its high byte."""
    byte_wide = lay["count"] == BITS_PER_BYTE and lay["high"] < BITS_PER_BYTE
    return BITS_PER_BYTE if byte_wide and _rx(v, "high_byte_caption").search(caption or "") else 0


def _apply(reg: dict, lay: dict, shift: int) -> None:
    """Put a layout's fields (and width, reset) on reg, shift bits up."""
    width = _bytes(lay["high"] + 1 + shift)
    reg["width_bits"] = max(reg["width_bits"] or 0, width)
    fields = [dict(f, lsb=f["lsb"] + shift) for f in lay["fields"]]
    for f in fields:
        f.setdefault("access", reg["access"])
    reg.setdefault("fields", [])
    reg["fields"] += fields
    if "reset_bits" in lay:
        reg["reset"] |= lay["reset_bits"] << shift
