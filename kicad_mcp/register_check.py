"""Check a register table against other sources: a reference table (field by field), the datasheet
pages its registers cite, and where its datasheet link points. Standard library only.

compare(candidate, reference) matches registers by offset and scores every reference register and
field; a register the candidate lacks scores wrong on every count, and nothing is skipped.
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

HOSTS = Path(__file__).parent / "data" / "datasheet_hosts.json"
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
    """offset -> register with ints, width, masks and fields (a draft or a loaded table alike)."""
    out = {}
    for r in t.get("registers", []):
        r = dict(r, offset=RS.num(r["offset"]), reset=RS.num(r.get("reset", 0)), width_bits=RS.num(r["width_bits"]))
        r["masks"] = RS.masks(r)
        out[r["offset"]] = r
    return out


def _hex(masks: dict) -> dict:
    return {k: hex(m) for k, m in masks.items()}


def compare(candidate: dict, reference: dict) -> dict:
    """{registers: {reference, found, missing, extra}, scores: {key: [right, total]}, accuracy:
    {key: fraction}, mismatches: [{offset, register, key, got, want}]}."""
    cand, ref = _regs(candidate), _regs(reference)
    scores = {k: [0, 0] for k in REGISTER_KEYS + FIELD_KEYS}
    bad = []

    def score(key, off, name, got, want):
        scores[key][1] += 1
        if got == want:
            scores[key][0] += 1
        else:
            bad.append({"offset": off, "register": name, "key": key, "got": got, "want": want})

    for off, w in sorted(ref.items()):
        c = cand.get(off)
        values = {"name": norm(w["name"]), "width": w["width_bits"], "reset": w["reset"], "access": w["access"],
                  "masks": _hex(w["masks"])}
        have = None if c is None else {"name": norm(c["name"]), "width": c["width_bits"], "reset": c["reset"],
                                        "access": c["access"], "masks": _hex(c["masks"])}
        for k in REGISTER_KEYS:
            score(k, off, w["name"], have and have[k], values[k])
        cf = {(f["lsb"], f["width"]): f for f in (c or {}).get("fields") or []}
        for f in w.get("fields") or []:
            span = (f["lsb"], f["width"])
            g = cf.get(span)
            label = f"{w['name']}.{f['name']}"
            score("field_range", off, label, list(span) if g else None, list(span))
            score("field_name", off, label, g and norm(g["name"]), norm(f["name"]))
            score("field_access", off, label, g and g.get("access"), f.get("access"))
    return {"registers": {"reference": len(ref), "found": len(set(ref) & set(cand)),
                          "missing": [hex(o) for o in sorted(set(ref) - set(cand))],
                          "extra": [hex(o) for o in sorted(set(cand) - set(ref))]},
            "scores": scores,
            "accuracy": {k: round(r / n, 3) if n else None for k, (r, n) in scores.items()},
            "mismatches": bad}


def check_pages(table: dict, texts: dict) -> list[dict]:
    """Registers whose cited page is not in texts ({page: text}) or does not show their name (or,
    failing that, their address as 0x0F / 0Fh): [{register, page, why}]. A name set with a subscript
    (T over HYST on the next line, other words between) counts as shown."""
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
    the text's words start with its name or one of its aliases (Texas Instruments Inc., TI), or None."""
    words = re.findall(r"[a-z0-9]+", str(text).lower())
    names = [(m, m) for m in sorted(set(_hosts().values()))] + list(_data()["aliases"].items())
    for alias, who in names:
        want = re.findall(r"[a-z0-9]+", alias.lower())
        if want and words[:len(want)] == want:
            return who
    return None


def datasheet_host(url: str) -> dict:
    """{host, manufacturer}: whose site a datasheet link is on (manufacturer None if not one of
    data/datasheet_hosts.json's manufacturer domains)."""
    host = (urlsplit(url).hostname or "").lower()
    who = next((m for dom, m in _hosts().items() if host == dom or host.endswith("." + dom)), None)
    return {"host": host, "manufacturer": who}
