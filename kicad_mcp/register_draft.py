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

VOCAB = Path(__file__).parent / "data" / "register_vocab.json"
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
def header(rows: list) -> tuple[list[str], int]:
    """Column labels (a merged header cell's label carried right, a sub-header row appended) and how
    many rows they took."""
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
        if short and any(not c for c in sub) and any(c for c in sub):
            labels = [f"{a} {_low(b)}".strip() for a, b in zip(labels, sub)]
            n = 2
    return labels, n


def roles(labels: list[str], v: dict) -> dict:
    """{role: column}: each column is read by the longest header phrase it holds (Register address
    is an address, not a register name), the leftmost such column taking the role. 'offset_bits':
    pointer-bit columns (P1 P0, B2 B1 B0)."""
    phrases = sorted(((p, r) for r, ps in v["roles"].items() for p in ps), key=lambda pr: -len(pr[0]))
    best = []
    for lab in labels:
        hit = next(((len(p), r) for p, r in phrases if re.search(r"(?<![a-z])" + re.escape(p) + r"(?![a-z])", lab)), None)
        best.append(hit)
    out: dict = {}
    for col in sorted(range(len(labels)), key=lambda c: (-(best[c] or (0,))[0], c)):
        if best[col] and best[col][1] not in out:
            out[best[col][1]] = col
    bits = _rx(v, "offset_bit_column")
    out["offset_bits"] = [i for i, lab in enumerate(labels) if bits.match(lab.split()[-1] if lab else "")]
    return out


def classify(table: dict, v: dict | None = None) -> str | None:
    """register_map, bit_layout or None (a table of anything else)."""
    v = v or vocab()
    labels, _ = header(table["rows"])
    r = roles(labels, v)
    if ("offset" in r or r["offset_bits"]) and any(k in r for k in ("name", "reset", "byte")) and len(table["rows"]) > 1:
        return REGISTER_MAP
    return BIT_LAYOUT if _layout_rows(table, v) else None


# ----------------------------------------------------------------------------- values
def access_of(text, v: dict) -> str | None:
    """The access type a cell's words name, or None."""
    t = _low(text).strip("() ")
    for acc, words in v["access"].items():
        if t in words:
            return acc
    for inner in re.findall(r"\(([^)]*)\)", _low(text)):
        a = access_of(inner, v)
        if a:
            return a
    return None


def value_of(text, v: dict) -> tuple[int | None, int | None]:
    """(value, width in bits) of a reset cell: binary 0011 1001, hex 399F / 0x00, all-x (unknown, its
    width still counted), or (None, None)."""
    t = re.sub(r"\s+", "", str(text or ""))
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
    labels, n = header(table["rows"])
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
def _bit_row(row, v):
    """(high bit, bit count) if the row numbers bits, else None."""
    texts = [_low(c) for c in row if c]
    m = _rx(v, "bit_range_row").search(" ".join(texts))
    if m and len(texts) <= 2:
        hi, lo = int(m.group(1)), int(m.group(2))
        return (hi, hi - lo + 1) if hi > lo else None
    lab = _rx(v, "bit_label")
    nums = [lab.match(t) for t in texts]
    if len(nums) >= BITS_PER_BYTE and all(nums):
        bits = [int(x.group(1)) for x in nums]
        if all(a - b == 1 for a, b in zip(bits, bits[1:])):
            return bits[0], len(bits)
    return None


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
    used = {x[0] for x in (bit, acc) if x}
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
    return {"names": names, "bits": bit and bit[0], "high": hi, "count": count, "tokens": tokens}


def _bit_columns(table, lay, v):
    """[(bit, x0, x1)]: where each bit sits, from the bit-number row's own cells, else the table's
    width (less a label column) shared evenly."""
    rows, cells = table["rows"], table.get("cells") or []
    hi, count = lay["high"], lay["count"]
    b = lay["bits"]
    if b is not None and b < len(cells):
        own = [(int(_rx(v, "bit_label").match(_low(c)).group(1)), x[0], x[1])
               for c, x in zip(rows[b], cells[b]) if c and x and _rx(v, "bit_label").match(_low(c))]
        if len(own) == count:
            return own
    row = rows[lay["names"]]
    xs = cells[lay["names"]] if lay["names"] < len(cells) else None
    x0 = xs[1][0] if xs and len(xs) > 1 and xs[1] and _rx(v, "layout_label").match(_low(row[0])) else table["bbox"][0]
    w = (table["bbox"][2] - x0) / count
    return [(hi - k, x0 + k * w, x0 + (k + 1) * w) for k in range(count)]


def _spans(table, lay, v):
    """[(text, high bit, low bit)] of the names row: each cell holds the bits whose middle lies
    under it. Without cell positions, one cell per bit."""
    row, cells = table["rows"][lay["names"]], table.get("cells") or []
    xs = cells[lay["names"]] if lay["names"] < len(cells) and len(cells[lay["names"]]) == len(row) else None
    first = 1 if row and _rx(v, "layout_label").match(_low(row[0])) else 0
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
    elif len(cell_resets) == count:
        out["reset_bits"] = sum(b << k for k, b in cell_resets.items())
    return out


def _owners(caption: str, regs: list[dict], v: dict) -> list[dict]:
    """Registers a layout's caption names: by the longest name in it, else by the addresses in it."""
    for line in reversed((caption or "").split(CAPTION_SEP)):
        cap = norm(line)
        named = [r for r in regs if len(norm(r["name"])) >= MIN_NAME and norm(r["name"]) in cap]
        if named:
            best = max(len(norm(r["name"])) for r in named)
            return [r for r in named if len(norm(r["name"])) == best]
    offs = set()
    for m in _rx(v, "offset_in_caption").finditer(caption or ""):
        offs.add(int(m.group(1), 16) if m.group(1) else int(m.group(2).replace(" ", ""), 2))
    return [r for r in regs if r["offset"] in offs]


# ----------------------------------------------------------------------------- the draft
def draft(tables: list[dict], v: dict | None = None) -> dict:
    """{registers: [...], tables: [{index, page, kind, registers}]} from all of a datasheet's tables:
    the registers of its register maps (first mention of an offset wins), each with the fields, width
    and reset of the bit layout its caption names (the first layout per register)."""
    v = v or vocab()
    kinds = [classify(t, v) for t in tables]
    regs: dict = {}
    for t, k in zip(tables, kinds):
        if k == REGISTER_MAP:
            for r in map_registers(t, v):
                regs.setdefault(r["offset"], r)
    ordered = sorted(regs.values(), key=lambda r: r["offset"])
    report, laid, last = [], set(), None
    for i, (t, k) in enumerate(zip(tables, kinds)):
        if k is None:
            continue
        owners = []
        if k == BIT_LAYOUT and (lay := layout_fields(t, v)):
            cap = t.get("caption", "")
            shift = _shift(lay, cap, v)
            owners = _owners(cap, ordered, v)
            if not owners and last and last[0] == t["page"] and lay["high"] == last[1]["high"] - last[1]["count"]:
                owners = last[2]             # the low half of a register split over two layouts
            owners = [r for r in owners if (r["offset"], shift, lay["high"]) not in laid]
            for r in owners:
                _apply(r, lay, shift)
                laid.add((r["offset"], shift, lay["high"]))
            last = (t["page"], lay, owners) if owners else None
        report.append({"index": i, "page": t["page"], "kind": k, "registers": [r["name"] for r in owners]})
    for r in ordered:
        r["width_bits"] = r["width_bits"] or DEFAULT_WIDTH
        if r.get("fields"):
            r["fields"] = _join(r["fields"])
        kinds_ = {f["access"] for f in r.get("fields", [])}
        if r.pop("_access_default", False) and len(kinds_) == 1:
            r["access"] = kinds_.pop()
    return {"registers": ordered, "tables": report}


def _join(fields: list[dict]) -> list[dict]:
    """Fields high bit first, a field continued in the next layout (byte 1 / byte 2) made one."""
    out: list[dict] = []
    for f in sorted(fields, key=lambda f: -f["lsb"]):
        p = out[-1] if out else None
        if p and p["name"] == f["name"] and p["access"] == f["access"] and p["lsb"] == f["lsb"] + f["width"]:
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
