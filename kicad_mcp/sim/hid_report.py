"""USB HID report descriptors: read one from firmware source, list its fields, decode a report.

A descriptor says what every bit of a report means: the usage (Button 3, X, Hat switch), the bit
offset and size, and the logical range a value may take (a field with the Null state flag may also
sit outside its range, meaning "no value": a centred hat). The firmware property tests take their
rules from here: each input lands in a field, and every value stays inside that field's range.
"""
from __future__ import annotations

import re

# item tags (HID 1.11, 6.2.2): (type, tag) -> name
_MAIN = {0x8: "input", 0x9: "output", 0xB: "feature", 0xA: "collection", 0xC: "end_collection"}
_GLOBAL = {0x0: "usage_page", 0x1: "logical_min", 0x2: "logical_max", 0x7: "report_size", 0x8: "report_id",
           0x9: "report_count"}
_LOCAL = {0x0: "usage", 0x1: "usage_min", 0x2: "usage_max"}
PAGES = {0x01: "Generic Desktop", 0x02: "Simulation Controls", 0x09: "Button"}
DESKTOP = {0x30: "X", 0x31: "Y", 0x32: "Z", 0x33: "Rx", 0x34: "Ry", 0x35: "Rz", 0x36: "Slider", 0x37: "Dial",
           0x38: "Wheel", 0x39: "Hat switch"}
SIMULATION = {0xC4: "Accelerator", 0xC5: "Brake"}       # what Android and Windows call a gamepad's triggers over Bluetooth


def descriptor_from_c(text: str, name: str | None = None) -> bytes:
    """The bytes of a C array initialiser (`static const uint8_t hid_report_desc[] = {...};`).
    name: the array; default the first array whose name holds 'report' and 'desc'."""
    text = re.sub(r"/\*.*?\*/|//[^\n]*", " ", text, flags=re.S)
    pat = (re.escape(name) if name else r"\w*report\w*desc\w*|\w*desc\w*report\w*")
    m = re.search(r"\b(" + pat + r")\s*\[[^\]]*\]\s*=\s*\{([^}]*)\}", text, re.I)
    if not m:
        raise ValueError(f"no C array {name or '*report*desc*'} = {{...}} found")
    out = []
    for tok in (t.strip() for t in m.group(2).split(",")):
        if not tok:
            continue
        if not re.fullmatch(r"0[xX][0-9a-fA-F]+|\d+", tok):
            raise ValueError(f"{m.group(1)}: {tok!r} is not a byte literal (macros are not expanded)")
        v = int(tok, 0)
        if v > 0xFF:
            raise ValueError(f"{m.group(1)}: {tok} does not fit a byte")
        out.append(v)
    return bytes(out)


def _signed(data: bytes) -> int:
    return int.from_bytes(data, "little", signed=True) if data else 0


def parse(desc: bytes) -> dict:
    """{input: [field], output: [field], feature: [field], report_ids: [...]}; a field is
    {name, page, usage, bit, size, min, max, const, null, report_id}, bit counted from the report's
    first byte after its id. Array (selector) fields get usage None."""
    g = {"usage_page": 0, "logical_min": 0, "logical_max": (0, 0), "report_size": 0, "report_count": 0, "report_id": None}
    stack, usages, ends = [], [], {}              # usages: (page or None, the first, the last) in the order of their items; ends: of a range half told
    out = {"input": [], "output": [], "feature": [], "report_ids": []}
    offset = {}                                   # (kind, report id) -> next bit
    i = 0
    while i < len(desc):
        b = desc[i]
        if b == 0xFE:                             # long item: skip
            if i + 2 >= len(desc):
                raise ValueError(f"byte {i}: long item runs past the end")
            i += 3 + desc[i + 1]
            continue
        size = (0, 1, 2, 4)[b & 3]
        typ, tag = (b >> 2) & 3, b >> 4
        if i + 1 + size > len(desc):
            raise ValueError(f"byte {i}: item 0x{b:02X} runs past the end of the descriptor")
        data = desc[i + 1:i + 1 + size]
        u = int.from_bytes(data, "little")
        i += 1 + size
        if typ == 1:                              # global
            key = _GLOBAL.get(tag)
            if tag == 0xA:
                stack.append(dict(g))
            elif tag == 0xB:
                if not stack:
                    raise ValueError("Pop with no Push")
                g = stack.pop()
            elif key == "logical_min":
                g[key] = _signed(data)
            elif key == "logical_max":
                g[key] = _signed(data), u         # which of them holds, the minimum says (Linux reads it so too)
            elif key == "report_id":
                g[key] = u
                if u not in out["report_ids"]:
                    out["report_ids"].append(u)
            elif key:
                g[key] = u
        elif typ == 2:                            # local
            key = _LOCAL.get(tag)
            what = (u >> 16 if size == 4 else None, u & 0xFFFF)         # an item of 4 bytes has its page with it
            if key == "usage":
                usages.append((what[0], what[1], what[1]))
            elif key:
                ends[key] = what
                if len(ends) == 2:
                    usages.append((ends["usage_min"][0], ends["usage_min"][1], ends["usage_max"][1]))
                    ends = {}
        elif typ == 0:                            # main
            kind = _MAIN.get(tag)
            if kind in ("input", "output", "feature"):
                const, var, null = bool(u & 1), bool(u & 2), bool(u & 0x40)
                lo = g["logical_min"]
                hi = g["logical_max"][lo >= 0]
                named = [(g["usage_page"] if page is None else page, n) for page, first, last in usages for n in range(first, last + 1)]
                key = (kind, g["report_id"])
                for n in range(g["report_count"]):
                    page, usage = named[min(n, len(named) - 1)] if named and var else (g["usage_page"], None)
                    out[kind].append({
                        "name": _name(page, usage, const), "page": page, "usage": usage,
                        "bit": offset.get(key, 0), "size": g["report_size"], "min": lo, "max": hi,
                        "const": const, "null": null, "array": not var and not const, "report_id": g["report_id"]})
                    offset[key] = offset.get(key, 0) + g["report_size"]
            usages, ends = [], {}
    for kind in ("input", "output", "feature"):
        for f in out[kind]:
            if not f["const"] and f["size"] < 32 and f["max"] >= 1 << f["size"] and f["min"] >= 0:
                raise ValueError(f"{kind} {f['name']}: logical maximum {f['max']} does not fit {f['size']} bits")
    return out


def _name(page, usage, const) -> str:
    if const:
        return "padding"
    if usage is None:
        return f"array ({PAGES.get(page, hex(page))})"
    if page == 0x09:
        return f"Button {usage}"
    if page == 0x01:
        return DESKTOP.get(usage, f"Desktop 0x{usage:02X}")
    if page == 0x02 and usage in SIMULATION:
        return SIMULATION[usage]
    return f"page 0x{page:X} usage 0x{usage:X}"


def report_bytes(fields: list, report_id=None) -> int:
    """Length in bytes of one report of these fields (without the id byte)."""
    bits = max((f["bit"] + f["size"] for f in fields if f["report_id"] == report_id), default=0)
    return (bits + 7) // 8


def decode(fields: list, data: bytes, report_id=None) -> list:
    """Each field's value, signed when its logical minimum is negative."""
    n = int.from_bytes(data, "little")
    vals = []
    for f in fields:
        if f["report_id"] != report_id:
            continue
        v = (n >> f["bit"]) & ((1 << f["size"]) - 1)
        if f["min"] < 0 and v >= 1 << (f["size"] - 1):
            v -= 1 << f["size"]
        vals.append(v)
    return vals


def violations(fields: list, data: bytes, report_id=None) -> list[str]:
    """Why a report breaks its descriptor: wrong length, or a value outside its field's logical
    range (a Null-state field may sit outside it: that is its "no value")."""
    want = report_bytes(fields, report_id)
    if len(data) != want:
        return [f"report is {len(data)} bytes, the descriptor says {want}"]
    out = []
    for f, v in zip([f for f in fields if f["report_id"] == report_id], decode(fields, data, report_id)):
        if f["const"] or f["array"] or f["null"]:
            continue
        if not f["min"] <= v <= f["max"]:
            out.append(f"{f['name']} = {v}, outside its logical range {f['min']}..{f['max']}")
    return out
