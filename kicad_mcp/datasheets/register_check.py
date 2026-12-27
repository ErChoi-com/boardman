"""Check a register table against other sources: a reference table (field by field), the datasheet
pages its registers cite, and where its datasheet link points. Standard library only.

compare(candidate, reference) matches registers by offset and fields by their bits, and scores every
register and field of either: one the candidate lacks, or one it has that the reference does not
(an invented register or field), scores wrong on every count, so a draft gains nothing by guessing.
A reference is read by its file type (READERS): a register table (.json). Another source, such as
an SVD peripheral, is one more reader returning the same {registers: [...]} shape.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from . import renode_stub as RS

HOSTS = Path(__file__).parents[1] / "data" / "datasheet_hosts.json"
REGISTER_KEYS = ("name", "width", "reset", "access", "masks")       # scored per reference register
FIELD_KEYS = ("field_range", "field_name", "field_access")          # scored per reference field
READERS = {".json": RS.load}
SUBSCRIPT_MAX = 5        # a line of one word this short is the subscript of a word on the line above


def norm(s) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


def read_reference(path) -> dict:
    """A reference register table by its file type (READERS)."""
    reader = READERS.get(Path(path).suffix.lower())
    if reader is None:
        raise ValueError(f"no reader for {Path(path).name}: references are {sorted(READERS)}")
    return reader(str(path))


def _regs(t: dict) -> dict:
    """offset -> register with ints, width, masks and fields (a draft or a loaded table alike). A
    raw draft can give one offset twice: the first keeps the offset, and each later one is keyed
    (offset, n) so compare scores it as invented rather than dropping it unseen."""
    out = {}
    for r in t.get("registers", []):
        r = dict(r, offset=RS.num(r["offset"]), reset=RS.num(r.get("reset", 0)), width_bits=RS.num(r["width_bits"]))
        r["masks"] = RS.masks(r)
        key, n = r["offset"], 1
        while key in out:
            key, n = (r["offset"], n), n + 1
        out[key] = r
    return out


def _order(key) -> tuple:
    """Sort key for offset keys: an offset, then its repeats."""
    return (key, 0) if isinstance(key, int) else key


def _hx(key) -> str:
    """An offset key as hex (a repeated offset keeps its count: 0x0#2)."""
    return hex(key) if isinstance(key, int) else f"{hex(key[0])}#{key[1] + 1}"


def _hex(masks: dict) -> dict:
    return {k: hex(m) for k, m in masks.items()}


def _values(r: dict | None) -> dict | None:
    """What REGISTER_KEYS compare of a register (None: no such register)."""
    return r and {"name": norm(r["name"]), "width": r["width_bits"], "reset": r["reset"], "access": r.get("access"),
                  "masks": _hex(r["masks"])}


def _field_values(f: dict | None) -> dict | None:
    """What FIELD_KEYS compare of a field (None: no such field)."""
    return f and {"field_range": [f["lsb"], f["width"]], "field_name": norm(f["name"]), "field_access": f.get("access")}


def compare(candidate: dict, reference: dict) -> dict:
    """{registers: {reference, found, missing, extra}, scores: {key: [right, total]}, accuracy:
    {key: fraction}, mismatches: [{offset, register, key, got, want}]}. Every register and field of
    the reference and every one the candidate invents (extra) counts once per key, so accuracy is
    right / (reference + invented): a missing one scores wrong (got None), and so does an invented
    one (want None)."""
    cand, ref = _regs(candidate), _regs(reference)
    scores = {k: [0, 0] for k in REGISTER_KEYS + FIELD_KEYS}
    bad = []

    def score(keys, off, name, got, want):
        for k in keys:
            scores[k][1] += 1
            g, w = got and got[k], want and want[k]
            if g == w:                  # a missing side is None; RS.masks refuses a None value on the other
                scores[k][0] += 1
            else:
                bad.append({"offset": off if isinstance(off, int) else off[0], "register": name, "key": k, "got": g, "want": w})

    for off in sorted(set(ref) | set(cand), key=_order):
        c, w = cand.get(off), ref.get(off)
        score(REGISTER_KEYS, off, (w or c)["name"], _values(c), _values(w))
        cf = {(f["lsb"], f["width"]): f for f in (c or {}).get("fields") or []}
        wf = {(f["lsb"], f["width"]): f for f in (w or {}).get("fields") or []}
        for span in sorted(set(wf) | set(cf), reverse=True):
            label = f"{(w or c)['name']}.{(wf.get(span) or cf.get(span))['name']}"
            score(FIELD_KEYS, off, label, _field_values(cf.get(span)), _field_values(wf.get(span)))
    return {"registers": {"reference": len(ref), "found": len(set(ref) & set(cand)),
                          "missing": [_hx(o) for o in sorted(set(ref) - set(cand), key=_order)],
                          "extra": [_hx(o) for o in sorted(set(cand) - set(ref), key=_order)]},
            "scores": scores,
            "accuracy": {k: round(r / n, 3) if n else None for k, (r, n) in scores.items()},
            "mismatches": bad}


def check_pages(table: dict, texts: dict) -> list[dict]:
    """Registers whose cited page is not in texts ({page: text}) or does not show their name (or,
    failing that, their address as 0x0F / 0Fh): [{register, page, why}]. A name set with a subscript
    (T over HYST on the next line, other words between) counts as shown, and so does a name inside a
    longer word (TEMP in Temperature: tables abbreviate). So a page that passes mentions the register;
    it does not show that the values were read there. Measured on the six shipped tables with their
    PDFs, citing each register on every other page of its datasheet passes 13.6% of the time (484 of
    3560). A stricter rule (the name as whole words, and the address or reset printed on the page)
    passes 4.3% but refuses 17 of the 73 correct citations: TI prints addresses as pointer bits (P1 P0)
    and resets in prose (T = 80 C) or as bit rows, so it is not used."""
    out = []
    for r in table.get("registers", []):
        page = r.get("page")
        if page is None:
            continue
        text = texts.get(page)
        if text is None:
            out.append({"register": r["name"], "page": page, "why": "no such page"})
            continue
        off = RS.num(r["offset"])
        forms = (f"0x{off:02x}", f"{off:02x}h")
        flat = text.lower().replace(" ", "")
        name = norm(r["name"])
        if name not in norm(text) and name not in _subscripted(text) and not any(f in flat for f in forms):
            out.append({"register": r["name"], "page": page, "why": "neither its name nor its address is on that page"})
    return out


def _subscripted(text: str) -> set[str]:
    """Each word of a line joined to the next line, where that line is one short word (its subscript),
    as norm gives them: '0 1 0 T (Read/Write)' over 'HYST' gives THYST (and 0HYST, READWRITEHYST ...)."""
    lines = text.splitlines()
    return {norm(w + sub) for above, sub in zip(lines, lines[1:])
            if len(sub.split()) == 1 and len(sub.strip()) <= SUBSCRIPT_MAX for w in above.split()}


@lru_cache(maxsize=1)
def _data() -> dict:
    return json.loads(HOSTS.read_text(encoding="utf-8"))


def _hosts() -> dict:
    return _data()["manufacturers"]


def maker_named(text: str) -> str | None:
    """The manufacturer (as data/datasheet_hosts.json names it) a Manufacturer field's text names:
    the text's words start with its name or one of its aliases (Texas Instruments Inc., TI), the
    longest that fits winning (TDK InvenSense is not TDK when both are names), or None."""
    words = re.findall(r"[a-z0-9]+", str(text).lower())
    names = [(m, m) for m in sorted(set(_hosts().values()))] + list(_data()["aliases"].items())
    fits = [(len(want), who) for alias, who in names
            if (want := re.findall(r"[a-z0-9]+", alias.lower())) and words[:len(want)] == want]
    return max(fits)[1] if fits else None


def datasheet_host(url: str) -> dict:
    """{host, manufacturer}: whose site a datasheet link is on, by the longest of
    data/datasheet_hosts.json's domains the host is or is under (manufacturer None if none)."""
    host = (urlsplit(url).hostname or "").lower()
    doms = [d for d in _hosts() if host == d or host.endswith("." + d)]
    return {"host": host, "manufacturer": _hosts()[max(doms, key=len)] if doms else None}
