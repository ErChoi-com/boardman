"""A datasheet's register tables come back as the register table they print: every register at its
address with its name, width, reset, access and fields, and the page it was read from; and a
written table is checked against its datasheet's pages, its link and a reference table.

The reader is two pieces (pdf_tables: PDF -> tables; register_draft: tables -> draft) and the
checker one (register_check); datasheet_tools puts them behind two MCP tools. A reader bug is a
model that silently answers wrongly (a register at the wrong address, a read-only bit made
writable, a reset value lost), so the draft is checked by round trip (a table printed from known
registers reads back as those registers) and on the wordings real datasheets use. The PDFs are made
here (tests/pdfgen.py), so no vendor datasheet is needed.
"""
from __future__ import annotations

import hashlib
import json
import string
import sys

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp import datasheet_tools as D
from kicad_mcp import pdf_tables as PT
from kicad_mcp import register_check as RC
from kicad_mcp import register_draft as RD
from kicad_mcp import renode_stub as RS
from quality import properties as P

import pdfgen as G

V = RD.vocab()
TI = "https://www.ti.com/lit/ds/symlink/demo75.pdf"
MAP = [["Pointer address", "Register name", "Type", "Power-on reset"],
       ["00h", "Temperature", "R", "0000h"], ["01h", "Configuration", "R/W", "00h"], ["02h", "T\nHYST", "R/W", "4B00h"]]
CONF = [["D7", "D6", "D5", "D4", "D3", "D2", "D1", "D0"], ["-", "-", "-", "FQ1", "FQ0", "POL", "CMP", "SHDN"],
        ["U-0 U-0 U-0 R/W-0 R/W-0 R/W-0 R/W-0 R/W-1"] + [None] * 7]
# what MAP and CONF print, as the draft should read it back
DEMO = [{"name": "Temperature", "offset": 0, "width_bits": 16, "reset": 0, "access": "r", "page": 2},
        {"name": "Configuration", "offset": 1, "width_bits": 8, "reset": 1, "access": "rw", "page": 2,
         "fields": [{"name": "FQ", "lsb": 3, "width": 2, "access": "rw"}, {"name": "POL", "lsb": 2, "width": 1, "access": "rw"},
                    {"name": "CMP", "lsb": 1, "width": 1, "access": "rw"}, {"name": "SHDN", "lsb": 0, "width": 1, "access": "rw"}]},
        {"name": "THYST", "offset": 2, "width_bits": 16, "reset": 0x4B00, "access": "rw", "page": 2}]


def _demo_pdf(path):
    """Page 1 prose; page 2 a register map and a bit layout under their captions; page 3 an empty
    ruled box (not a table) and a table of something else."""
    G.write(path, [
        G.text(50, 50, ["DEMO75 digital temperature sensor", "Address 1001 A2 A1 A0"]),
        G.text(50, 60, ["Table 1. Register Map"]) + G.table(50, 80, [70, 90, 50, 80], MAP, row_h=22)
        + G.text(50, 200, ["Table 2. Configuration Register"]) + G.table(50, 220, [30] * 8, CONF),
        G.table(50, 80, [60, 60], [["", ""], ["", ""]]) + G.text(50, 200, ["Electrical"])
        + G.table(50, 220, [80, 40, 40], [["Parameter", "Min", "Max"], ["Supply", "2.7", "5.5"]])])
    return str(path)


def _write(work, name, t):
    p = work / name
    p.write_text(json.dumps(t), encoding="utf-8")
    return str(p)


# ----------------------------------------------------------------------------- pdf_tables
def test_pages_are_parsed_within_the_document():
    """Catches: a range read one short, a page past the end or page 0 accepted, a reversed range."""
    assert PT.parse_pages(None, 3) == PT.parse_pages("", 3) == [1, 2, 3]
    assert PT.parse_pages("3, 1-2,2", 5) == [1, 2, 3] and PT.parse_pages([4, "2-3"], 5) == [2, 3, 4]
    for bad in ("0", "6", "3-1", "2-9"):
        try:
            PT.parse_pages(bad, 5)
        except ValueError as e:
            assert bad in str(e) and "1..5" in str(e)
        else:
            raise AssertionError(f"accepted pages {bad!r}")


def test_a_pdf_gives_its_tables_with_pages_captions_and_cells(work):
    """Catches: a table on the wrong page, its caption lost (the bit layout is found by it), a
    merged cell given text twice, cell positions dropped (bits are placed by them), an empty ruled
    box returned as a table, a subscript's line break lost, the hash of another file."""
    pdf = _demo_pdf(work / "demo.pdf")
    r = PT.read(pdf)
    assert r["page_count"] == 3 and r["sha256"] == hashlib.sha256((work / "demo.pdf").read_bytes()).hexdigest()
    assert [(t["page"], t["rows"]) for t in r["tables"]] == [(2, MAP), (2, CONF), (3, [["Parameter", "Min", "Max"], ["Supply", "2.7", "5.5"]])]
    assert r["tables"][0]["caption"].endswith("Table 1. Register Map")
    assert r["tables"][1]["caption"].endswith("Table 2. Configuration Register")
    assert r["tables"][1]["cells"][0] == [[50 + 30 * i, 80 + 30 * i] for i in range(8)]
    assert r["tables"][1]["cells"][2] == [[50, 290]] + [None] * 7
    assert "DEMO75" in r["text"][1] and set(r["text"]) == {1, 2, 3}
    only = PT.read(pdf, "2", tables=False)
    assert only["tables"] == [] and set(only["text"]) == {2}


def test_a_missing_pdf_or_pdfplumber_is_named(work):
    """Catches: a missing file reported as an empty datasheet, a bare ModuleNotFoundError that
    does not say what to install."""
    try:
        PT.read(work / "none.pdf")
    except FileNotFoundError as e:
        assert "none.pdf" in str(e)
    else:
        raise AssertionError("read a PDF that is not there")
    saved = sys.modules.get("pdfplumber")
    sys.modules["pdfplumber"] = None                # import pdfplumber now raises ImportError
    try:
        PT.read(work / "none.pdf")
    except ImportError as e:
        assert "pip install pdfplumber" in str(e)
    else:
        raise AssertionError("no pdfplumber, no error")
    finally:
        if saved is None:
            del sys.modules["pdfplumber"]
        else:
            sys.modules["pdfplumber"] = saved


# ----------------------------------------------------------------------------- register_draft: round trips
NAMES = ["CONFIG", "STATUS", "TEMP_OUT", "LIMIT_HI", "LIMIT_LO", "DEVICE_ID", "CTRL_REG1", "INT_SRC", "FIFO_CTRL"]
ACCESS_WORDS = {"r": ["R", "Read only", "read-only"], "rw": ["R/W", "Read/Write", "rw"], "w": ["W", "write only"]}


def _registers(rng):
    offs = sorted(rng.sample(range(0x40), rng.randint(1, 6)))
    out = []
    for name, off in zip(rng.sample(NAMES, len(offs)), offs):
        width = rng.choice((8, 16))
        out.append({"name": name, "offset": off, "width_bits": width, "reset": rng.randrange(1 << width),
                    "access": rng.choice(sorted(ACCESS_WORDS)), "page": 7})
    return out


def _print_map(regs, rng):
    """A register map as a datasheet prints it, in one of the wordings the vocabulary knows."""
    head = [rng.choice(V["roles"][k]).title() for k in ("offset", "name", "access", "reset")]
    hexes = [lambda o: f"{o:02X}h", lambda o: f"0x{o:02X}", lambda o: f"{o:02x}"]
    fmt_off = rng.choice(hexes)
    rows = [head] + [[fmt_off(r["offset"]), r["name"], rng.choice(ACCESS_WORDS[r["access"]]),
                      f"{r['reset']:0{r['width_bits'] // 4}X}h" if rng.random() < .5 else
                      " ".join(f"{r['reset']:0{r['width_bits']}b}"[i:i + 8] for i in range(0, r["width_bits"], 8))]
                     for r in regs]
    return {"page": 7, "caption": "Table 3. Register Map", "rows": rows}


def test_a_printed_register_map_reads_back_as_its_registers():
    """Round trip: registers printed as a register map (header words, address style, access words
    and reset in hex or binary each picked at random from the vocabulary) are drafted back exactly.
    Catches: a column taken for the wrong role, 0x / h / bare hex addresses misread, a binary reset
    read as hex, the width taken from somewhere other than the reset's digits, an access word lost."""
    P.round_trip(lambda case: _print_map(*case), lambda table: RD.draft([table])["registers"],
                 lambda rng: (_registers(rng), rng), eq=lambda back, case: back == case[0], seeds=range(60))


def _fields(rng, width):
    """A random partition of width bits into named fields (some reserved) with accesses."""
    out, bit = [], width
    names = iter(rng.sample([a + b for a in string.ascii_uppercase for b in "XYZQ"], width))
    while bit:
        w = rng.randint(1, min(4, bit))
        f = {"name": next(names), "lsb": bit - w, "width": w, "access": rng.choice(("r", "rw", "w")),
             "reset": rng.randrange(1 << w)}
        out.append(None if rng.random() < .2 else f)
        if out[-1] is None:
            out[-1] = {"reserved": True, "lsb": bit - w, "width": w}
        bit -= w
    return out


def _print_layout(fields, width, rng):
    """A bit layout as datasheets print it: a bit-number row (D15 .. / 15 ..), the names row with a
    multi-bit field merged across its bits, an access row R/W-0 .. in one merged cell."""
    style = rng.choice(("D{}", "{}", "Bit {}"))
    x0, w = 40.0, 20.0
    bits = [style.format(b) for b in range(width - 1, -1, -1)]
    names, name_cells, tokens = [], [], []
    for f in fields:
        lo_x = x0 + (width - 1 - (f["lsb"] + f["width"] - 1)) * w
        names += ["-" if f.get("reserved") else f["name"]] + [None] * (f["width"] - 1)
        name_cells += [[lo_x, lo_x + f["width"] * w]] + [None] * (f["width"] - 1)
        for b in range(f["width"] - 1, -1, -1):
            acc = "U" if f.get("reserved") else {"r": "R", "rw": "R/W", "w": "W"}[f["access"]]
            tokens.append(f"{acc}-{0 if f.get('reserved') else (f['reset'] >> b) & 1}")
    rows = [bits, names, [" ".join(tokens)] + [None] * (width - 1)]
    cells = [[[x0 + i * w, x0 + (i + 1) * w] for i in range(width)], name_cells, [[x0, x0 + width * w]] + [None] * (width - 1)]
    return {"page": 9, "caption": "Figure 4. CONFIG Register", "rows": rows, "cells": cells,
            "bbox": [x0, 0, x0 + width * w, 60]}


def test_a_printed_bit_layout_reads_back_as_its_fields():
    """Round trip: fields printed as a bit layout (D15.. or 15.. or Bit 15.. numbering, merged
    cells for wide fields, reserved bits as dashes, an access-and-reset row) come back with each
    field's bits, name and access, and the reset from the access row. Catches: a merged cell given
    one bit, bits counted from the wrong end, a reserved bit made a field, an access or reset bit
    taken from a neighbour."""
    def case(rng):
        width = rng.choice((8, 16))
        return width, _fields(rng, width), rng

    def back(c):
        width, fields, rng = c
        return RD.layout_fields(_print_layout(fields, width, rng))

    def same(c, got):
        width, fields, _ = c
        want = [{k: f[k] for k in ("name", "lsb", "width", "access")} for f in fields if not f.get("reserved")]
        reset = sum(f["reset"] << f["lsb"] for f in fields if not f.get("reserved"))
        return got == {"high": width - 1, "count": width, "fields": want, "reset_bits": reset}

    P.for_all(lambda rng: case(rng), lambda c: same(c, back(c)), seeds=range(60))


# ----------------------------------------------------------------------------- register_draft: wordings
def test_the_draft_reads_the_demo_tables_and_ignores_others():
    """The map gives names, addresses, widths (from the reset's digits), resets and access; the
    layout under 'Configuration Register' gives that register its fields and reset bit; the
    parameter table is no register table. Catches: a subscript left split (T / HYST), a layout
    given to the wrong register, its reset bit lost, a non-register table drafted."""
    tables = [{"page": 2, "caption": "Table 1. Register Map", "rows": MAP},
              {"page": 2, "caption": "HYST / Table 2. Configuration Register", "rows": CONF},
              {"page": 3, "caption": "Electrical", "rows": [["Parameter", "Min", "Max"], ["Supply", "2.7", "5.5"]]}]
    d = RD.draft(tables)
    assert d["registers"] == DEMO, d["registers"]
    assert [(t["kind"], t["registers"]) for t in d["tables"]] == [("register_map", []), ("bit_layout", ["Configuration"])]


def test_pointer_bits_msb_lsb_rows_and_skipped_rows():
    """TI's pointer-bit maps (P1 P0 columns), Microchip's MSB / LSB row pairs (one register, two
    rows), merged header labels carried right with a sub-header row, Reserved rows skipped, an
    unknown 'Output' reset, access in a name's parenthesis. Catches: the address read from the
    wrong columns, an MSB/LSB pair read as two registers or one byte, a reserved row drafted, a
    second row's continuation given to the row after a skipped one."""
    ti = {"page": 16, "caption": "", "rows": [
        ["P1", "P0", "Register"], ["0", "0", "Temperature (Read Only)"], ["0", "1", "Configuration (Read/Write)"],
        ["1", "0", "Reserved"], ["1", "1", "TOS (Read/Write)"]]}
    assert [(r["name"], r["offset"], r["access"], r["width_bits"]) for r in RD.map_registers(ti)] == [
        ("Temperature", 0, "r", None), ("Configuration", 1, "rw", None), ("TOS", 3, "rw", None)]
    mchp = {"page": 17, "caption": "", "rows": [
        ["Register\nPointer\n(Hex)", "MSB/\nLSB", "Bit Assignment", None], [None, None, "7", "6"],
        ["0x05", "MSB", "SIGN", "x"], [None, "LSB", "a", "b"], ["0x06", "MSB", "0", "0"], [None, "LSB", "0", "1"],
        ["0x08", "", "0", "0"], [None, "LSB", "", ""]]}
    assert RD.header(mchp["rows"])[1] == 2
    assert [(r["name"], r["offset"], r["width_bits"]) for r in RD.map_registers(mchp)] == [
        ("R05", 5, 16), ("R06", 6, 16), ("R08", 8, 8)]
    st = {"page": 31, "caption": "", "rows": [
        ["Name", "Type", "Register address", None, "Default"], [None, None, "Hex", "Binary", None],
        ["Reserved (do not modify)", "", "00 - 06", "", "Reserved"], ["STATUS_REG_AUX", "r", "07", "000 0111", "Output"],
        ["WHO_AM_I", "r", "0F", "000 1111", "00110011"], ["", "", "", "", ""]]}
    assert [(r["name"], r["offset"], r["reset"], r["width_bits"], r["access"]) for r in RD.map_registers(st)] == [
        ("STATUS_REG_AUX", 7, 0, None, "r"), ("WHO_AM_I", 0x0F, 0x33, 8, "r")]


def test_values_and_access_words():
    """Catches: a binary reset read as hex, an all-x reset taken as 0 with no width, 'Output' read
    as a value, an access word missed inside parentheses."""
    assert RD.value_of("0011 1001 1001 1111", V) == (0x399F, 16)
    assert RD.value_of("xxxx xxxx", V) == (None, 8) and RD.value_of("XXXXXXXX", V) == (None, 8)
    assert RD.value_of("0x4B00", V) == (0x4B00, 16) and RD.value_of("60A0h", V) == (0x60A0, 16)
    for none in ("Output", "N/A", "-", "", None, "25°C"):
        assert RD.value_of(none, V) == (None, None), none
    assert RD.access_of("(Read Only)", V) == "r" and RD.access_of("Temperature (Read/Write)", V) == "rw"
    assert RD.access_of("R/C", V) == "w1c" and RD.access_of("Temperature", V) is None
    assert RD.access_of("Limit (C) (Read Only)", V) == "r"


def test_layouts_without_bit_numbers_and_split_over_two_tables():
    """ST's caption-only layouts (one row of 8 names, no bit numbers), Microchip's 16-bit register
    printed as two byte-wide layouts (the second captioned by the first), TI's 'Byte 1' / 'Byte 2'
    halves of one register, a layout owned by the address in its caption, reset bits under each
    name, a field named twice merged only when adjacent. Catches: an 8-name row read as anything but
    bits 7..0, the low half given to no register or to the high byte, Byte 1 not shifted up, a
    layout's address caption ignored, a reset bit read as part of a name."""
    regs = {"page": 30, "caption": "", "rows": [["Register", "Address", "Default"], ["CTRL_REG1", "20", "00000111"],
                                                 ["CONFIG", "01", "0000h"], ["THIGH", "03", "5000h"], ["ID", "06", "0054h"]]}
    st = {"page": 35, "caption": "8.8 CTRL_REG1 (20h) / Table 29. CTRL_REG1 register",
          "rows": [["ODR3", "ODR2", "ODR1", "ODR0", "LPen", "Zen", "Yen", "Xen"]]}
    hi = {"page": 18, "caption": "REGISTER 5-2: CONFIG: CONFIGURATION REGISTER ( ADDRESS '0000 0001'b)",
          "rows": [["U-0 U-0 U-0 U-0 U-0 R/W-0 R/W-0 R/W-0"], ["-", "-", "-", "-", "-", "T\nHYST", None, "SHDN"],
                   ["bit 15 bit 8"]],
          "cells": [[[0, 80]], [[0, 10], [10, 20], [20, 30], [30, 40], [40, 50], [50, 70], None, [70, 80]], [[0, 80]]],
          "bbox": [0, 0, 80, 30]}
    lo = {"page": 18, "caption": "- - SHDN / bit 15 bit 8",
          "rows": [["R/W-0 R/W-0 R/W-0 R-0 R/W-0 R/W-0 R/W-0 R/W-0"], ["Crit. Lock", "Win. Lock", "Int. Clear", "Alert Stat.",
                                                                    "Alert Cnt.", "Alert Sel.", "Alert Pol.", "Alert Mod."], ["bit 7 bit 0"]]}
    d70 = ["D7", "D6", "D5", "D4", "D3", "D2", "D1", "D0"]
    b1 = {"page": 17, "caption": "Table 6-12. Byte 1 of THIGH Register",
          "rows": [d70, [f"H{b}\n(H{b + 1})" for b in range(11, 3, -1)]],
          "cells": [[[10 * i, 10 + 10 * i] for i in range(8)]] * 2, "bbox": [0, 0, 80, 20]}
    b2 = {"page": 17, "caption": "Table 6-13. Byte 2 of THIGH Register",
          "rows": [d70, ["H3\n(H4)", "H2\n(H3)", "H1\n(H2)", "H0\n(H1)", "0\n(H0)", "0\n(0)", "0\n(0)", "0\n(0)"]],
          "cells": [[[10 * i, 10 + 10 * i] for i in range(8)]] * 2, "bbox": [0, 0, 80, 20]}
    by_addr = {"page": 27, "caption": "REGISTER 5-5: MANUFACTURER ID ( ADDRESS 06h)",
               "rows": [["Manufacturer\n0", "ID\n1", "k\n0", "y\n1", "z\n0", "w\n1", "v\n0", "u\n0"]]}
    d = RD.draft([regs, st, hi, lo, b1, b2, by_addr])
    got = {r["name"]: r for r in d["registers"]}
    assert [(f["name"], f["lsb"], f["width"]) for f in got["CTRL_REG1"]["fields"]] == [
        ("ODR", 4, 4), ("LPEN", 3, 1), ("ZEN", 2, 1), ("YEN", 1, 1), ("XEN", 0, 1)]
    conf = got["CONFIG"]
    assert [(f["name"], f["lsb"], f["width"], f["access"]) for f in conf["fields"]] == [
        ("THYST", 9, 2, "rw"), ("SHDN", 8, 1, "rw"), ("CRITLOCK", 7, 1, "rw"), ("WINLOCK", 6, 1, "rw"),
        ("INTCLEAR", 5, 1, "rw"), ("ALERTSTAT", 4, 1, "r"), ("ALERTCNT", 3, 1, "rw"), ("ALERTSEL", 2, 1, "rw"),
        ("ALERTPOL", 1, 1, "rw"), ("ALERTMOD", 0, 1, "rw")] and conf["width_bits"] == 16
    assert got["THIGH"]["fields"] == [{"name": "H", "lsb": 4, "width": 12, "access": "rw"}] and got["THIGH"]["width_bits"] == 16
    ids = got["ID"]
    assert [(f["name"], f["lsb"]) for f in ids["fields"]] == [("MANUFACTURER", 7), ("ID", 6), ("K", 5), ("Y", 4),
                                                              ("Z", 3), ("W", 2), ("V", 1), ("U", 0)]
    assert ids["reset"] == 0x54, hex(ids["reset"])


def test_merged_cells_mixed_access_and_unknown_resets():
    """A caption-only layout with a merged cell (no bit numbers: bits shared out by width), a note
    column beside the bits, a field whose bits differ in access, unknown (x) reset bits. Catches: a
    merged cell counted as one bit, a note column made a field, one access forced on a field whose
    bits differ, x reset bits read as 0."""
    merged = {"caption": "Figure 5. MODE register", "rows": [["A", None, "B", "C", "D", "E", "F", "G"]],
              "cells": [[[0, 20], None] + [[20 + 10 * i, 30 + 10 * i] for i in range(6)]], "bbox": [0, 0, 80, 10]}
    assert [(f["name"], f["lsb"], f["width"]) for f in RD.layout_fields(merged)["fields"]] == [
        ("A", 6, 2), ("B", 5, 1), ("C", 4, 1), ("D", 3, 1), ("E", 2, 1), ("F", 1, 1), ("G", 0, 1)]
    noted = {"caption": "", "rows": [["D7", "D6", "D5", "D4", "D3", "D2", "D1", "D0", ""],
                                     ["MODE", None, "-", None, None, None, None, "EN", "see 7.3"],
                                     ["R/W-x R-x U-0 U-0 U-0 U-0 U-0 R/W-1"] + [None] * 8],
             "cells": [[[10 * i, 10 + 10 * i] for i in range(9)],
                       [[0, 20], None, [20, 70], None, None, None, None, [70, 80], [80, 95]], [[0, 95]] + [None] * 8],
             "bbox": [0, 0, 95, 30]}
    lay = RD.layout_fields(noted)
    assert lay["fields"] == [{"name": "MODE", "lsb": 6, "width": 2}, {"name": "EN", "lsb": 0, "width": 1, "access": "rw"}]
    assert "reset_bits" not in lay


def test_ambiguous_or_foreign_tables_give_nothing_rather_than_a_guess():
    """Catches: a layout whose names do not fill its bits given fields anyway, a bit row that counts
    up read as bits, a caption naming no register attached to one, a table with no rows classified,
    a lone 'bit 3 bit 3' range taken for a layout, numbered names merged across a gap."""
    assert RD.header([]) == ([], 0) and RD.classify({"rows": []}) is None
    assert RD.layout_fields({"rows": [["D7", "D6", "D5", "D4", "D3", "D2", "D1", "D0"], ["A", "B"]], "caption": ""})["fields"] == []
    assert RD.layout_fields({"rows": [["0", "1", "2", "3", "4", "5", "6", "7"], ["A"] * 8], "caption": ""}) is None
    assert RD.layout_fields({"rows": [["bit 3 bit 3"], ["A"]], "caption": ""}) is None
    assert RD.layout_fields({"rows": [["A", "B"]], "caption": "Register 1"}) is None
    assert RD.layout_fields({"rows": [["R-0 R-0"], [None, None]], "caption": ""}) is None
    assert not RD._counts_down("LIR_INT1", "D4D_INT1") and not RD._counts_down("T11", "T9") and RD._counts_down("I0.7", "I0.6")
    lay = {"page": 5, "caption": "Table 9. Something else", "rows": [["D7", "D6", "D5", "D4", "D3", "D2", "D1", "D0"], ["A"] * 8]}
    regs = {"page": 5, "caption": "", "rows": [["Address", "Name"], ["00h", "CTRL"]]}
    d = RD.draft([regs, lay])
    assert "fields" not in d["registers"][0] and d["tables"][1]["registers"] == []


# ----------------------------------------------------------------------------- register_check
def _ref():
    return {"part": "DEMO75", "bus": "i2c", "registers": json.loads(json.dumps(DEMO))}


def test_compare_scores_every_reference_field_and_names_each_mismatch():
    """A table compared with itself scores every key 1.0; each kind of mistake costs exactly its
    key and is listed with the register (and field) at fault; a register the candidate lacks scores
    wrong on every key. Catches: a key never compared, a missing register skipped instead of
    counted wrong, a mismatch not naming where it is."""
    same = RC.compare(_ref(), _ref())
    assert set(same["accuracy"].values()) == {1.0} and same["registers"] == {"reference": 3, "found": 3, "missing": [], "extra": []}
    breaks = {"name": lambda r: r.update(name="CFG"), "width": lambda r: r.update(width_bits=16),
              "reset": lambda r: r.update(reset=0), "access": lambda r: r.update(access="r"),
              "field_range": lambda r: r["fields"][0].update(lsb=2), "field_name": lambda r: r["fields"][1].update(name="P"),
              "field_access": lambda r: r["fields"][3].update(access="r")}

    def check(case):
        key, cand = case
        c = RC.compare(cand, _ref())
        assert set(c["accuracy"].values()) == {1.0}, c["mismatches"]

    def gen(rng):
        return rng.choice(sorted(breaks)), _ref()

    def break_it(case):
        key, cand = case
        breaks[key](cand["registers"][1])

    P.catches(check, gen, break_it=break_it, named=lambda case: ["Configuration"], seeds=range(20))
    cand = _ref()
    del cand["registers"][2]
    cand["registers"].append({"name": "X", "offset": 9, "width_bits": 8, "access": "r"})
    c = RC.compare(cand, _ref())
    assert c["registers"] == {"reference": 3, "found": 2, "missing": ["0x2"], "extra": ["0x9"]}
    assert all(c["scores"][k][0] == c["scores"][k][1] - 1 for k in RC.REGISTER_KEYS), c["scores"]


def test_cited_pages_must_show_the_register(work):
    """Catches: a page past the end accepted, a register cited on a page that never mentions it,
    a page that gives only the address (0x0F or 0Fh) refused, a register with no page checked."""
    t = {"registers": [{"name": "WHO_AM_I", "offset": 15, "page": 3}, {"name": "CTRL", "offset": 0x20, "page": 3},
                       {"name": "OUT", "offset": 1, "page": 9}, {"name": "ODD", "offset": 2},
                       {"name": "MISS", "offset": 0x1F, "page": 4}]}
    texts = {3: "WHO_AM_I is a dummy register\nWrite 20H to the register", 4: "Register 0x1E and 0x20"}
    assert RC.check_pages(t, texts) == [
        {"register": "OUT", "page": 9, "why": "no such page"},
        {"register": "MISS", "page": 4, "why": "neither its name nor its address is on that page"}]
    texts[4] += "; 1f h"
    assert RC.check_pages(t, texts) == [{"register": "OUT", "page": 9, "why": "no such page"}]


def test_datasheet_links_are_placed_by_host(work):
    """Catches: a distributor's look-alike host taken for the manufacturer (ti.com.example.net,
    notti.com), a manufacturer's subdomain refused, a reference of an unknown kind read anyway."""
    assert RC.datasheet_host(TI) == {"host": "www.ti.com", "manufacturer": "Texas Instruments"}
    assert RC.datasheet_host("https://WW1.Microchip.com/x.pdf")["manufacturer"] == "Microchip"
    for other in ("https://ti.com.example.net/a.pdf", "https://notti.com/a.pdf", "https://www.mouser.com/ds/ti/demo.pdf"):
        assert RC.datasheet_host(other)["manufacturer"] is None, other
    ref = _write(work, "ref.json", _ref())
    assert RC.read_reference(ref)["registers"][2]["reset"] == 0x4B00
    try:
        RC.read_reference(work / "part.svd")
    except ValueError as e:
        assert "part.svd" in str(e) and ".json" in str(e)
    else:
        raise AssertionError("read an .svd with no reader")


# ----------------------------------------------------------------------------- the two tools
def test_read_datasheet_tables_gives_tables_draft_schema_and_text(work):
    """Catches: a non-register table sent to the caller, the draft or the format missing, page
    text not sent when asked (reset values often sit in prose), text of every page sent instead of
    the register pages, a pages argument ignored."""
    pdf = _demo_pdf(work / "demo.pdf")
    r = D.read_datasheet_tables(pdf)
    assert [(t["page"], t["kind"]) for t in r["tables"]] == [(2, "register_map"), (2, "bit_layout")]
    assert r["other_tables"] == 1 and "text" not in r and r["page_count"] == 3
    assert r["draft"] == {"part": "", "bus": "", "datasheet": "", "registers": DEMO}
    assert r["schema"] == RS.__doc__ and "check(register_table=" in r["next"]
    assert set(D.read_datasheet_tables(pdf, include_text=True)["text"]) == {2}
    one = D.read_datasheet_tables(pdf, pages="1", include_text=True)
    assert set(one["text"]) == {1} and one["tables"] == [] and one["draft"]["registers"] == []


def test_check_register_table_validates_and_cross_checks(work):
    """Catches: a broken table reported ok, a missing or non-manufacturer link or a register with
    no page passed silently, a wrong page cited passing, the reference comparison not run."""
    pdf = _demo_pdf(work / "demo.pdf")
    bad = D.check_register_table(_write(work, "bad.json", {"part": "X", "bus": "uart", "registers": []}))
    assert bad["ok"] is False and "bus must be" in bad["errors"][0]
    t = dict(_ref(), datasheet=TI)
    t["registers"][2].update(name="TOS", page=1)    # page 1 names neither TOS nor 02h
    good = D.check_register_table(_write(work, "t.json", t), _write(work, "ref.json", _ref()), pdf)
    assert good["ok"] is False and good["warnings"] == [] and good["datasheet"]["manufacturer"] == "Texas Instruments"
    assert good["pages"]["checked"] == [1, 2] and good["pages"]["wrong"] == [
        {"register": "TOS", "page": 1, "why": "neither its name nor its address is on that page"}]
    assert good["compare"]["accuracy"]["name"] == round(2 / 3, 3)
    t["registers"][2]["page"] = 2                   # 02h is printed on page 2: the address alone passes
    assert D.check_register_table(_write(work, "t.json", t), pdf=pdf)["ok"] is True
    t.update(datasheet="https://www.mouser.com/ds/demo75.pdf")
    del t["registers"][0]["page"]
    w = D.check_register_table(_write(work, "t.json", t))
    assert w["ok"] is True and w["warnings"] == ["datasheet link is on www.mouser.com, not a known manufacturer's site",
                                                 "no page for Temperature"]
    del t["datasheet"]
    assert D.check_register_table(_write(work, "t.json", t))["warnings"][0] == "no datasheet link"
