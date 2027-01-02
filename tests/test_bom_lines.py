"""BOM lines: what is one part is one line, what isn't is two. A thermistor of value 10k in 0603, with a symbol and a part number of its own, was put on
the line of the 10k resistors (it has their value and footprint), and the board would have got a resistor as its sensor."""
from __future__ import annotations

import csv

from kicad_mcp.app import load
from kicad_mcp.design.project import create_project
from kicad_mcp.output import cost as C, fab as F
from kicad_mcp.pcb.board import place_footprint, set_board_outline
from kicad_mcp.pcb.pcb_more import set_footprint_field
from quality import properties as P

R0603 = "Resistor_SMD:R_0603_1608Metric"
# a part as its buyer sees it: value, reference letters, symbol description in the ways KiCad draws it, fields in the names people use
THINGS = {
    "resistor": ("10k", ["R"], ["Resistor", "Resistor, US symbol", "Resistor, small symbol", "Resistor, small US symbol"], {}),
    "shunt with letters of its own": ("10k", ["RS"], ["Resistor"], {}),              # the same part as the resistor
    "thermistor": ("10k", ["TH", "RT", "R"], ["Temperature dependent resistor, negative coefficient"], {}),
    "thermistor by number": ("10k", ["TH"], ["Temperature dependent resistor, negative coefficient"], {("MPN", "Mfr. Part #", "Manufacturer Part Number"): "NCP18XH103F03RB"}),
    "precise resistor": ("10k", ["R"], ["Resistor", "Resistor, small symbol"], {("MPN", "Mouser Part Number"): "ERA3AEB103V"}),
    "resistor by the fab's number": ("10k", ["R", "RS"], ["Resistor", ""], {("LCSC", "JLCPCB Part"): "C25804"}),
    "other maker": ("10k", ["R"], ["Resistor"], {("Manufacturer",): "Yageo", ("Tolerance",): "0.1 %"}),
    "tighter": ("10k", ["R"], ["Resistor"], {("Manufacturer",): "Yageo", ("Tolerance",): "0.01%"}),
    "1k": ("1k", ["R"], ["Resistor"], {}),
}
SAME = {"shunt with letters of its own": "resistor"}


def _board(work, parts, n=[0]):
    n[0] += 1
    b = create_project(str(work / f"b{n[0]}"), "t")["board"]
    set_board_outline(b, 100, 100, 60, 40)
    for i, (ref, value, text, fields) in enumerate(parts):
        place_footprint(b, R0603, ref, value, 105 + 5 * (i % 10), 105 + 5 * (i // 10))
        for k, v in {**({"Description": text} if text else {}), **fields}.items():
            set_footprint_field(b, ref, k, v)
    return b


def test_a_line_is_one_part_and_a_part_one_line(work):
    """Random mixes of the parts above on one board, by the price estimate's lines too. Catches: a thermistor, a precision resistor or another maker's
    part on the plain resistors' line; equal resistors split because one is drawn small or as US symbol or is called RS1; a line dropped where two get
    the same name."""
    def gen(rng):
        used, parts = {}, []
        for kind in rng.sample(sorted(THINGS), rng.randint(2, 6)):
            value, letters, texts, fields = THINGS[kind]
            for _ in range(rng.randint(1, 3)):
                letter = rng.choice(letters)
                used[letter] = used.get(letter, 0) + 1
                parts.append((kind, (f"{letter}{used[letter]}", value, rng.choice(texts), {rng.choice(names): v for names, v in fields.items()})))
        rng.shuffle(parts)
        return parts

    def holds(parts, out):
        lines, priced = out
        want: dict = {}
        for kind, (ref, *_) in parts:
            want.setdefault(SAME.get(kind, kind), set()).add(ref)
        if {"other maker", "tighter"} & want.keys() and "resistor" in want:     # a plain one could be either: not judged here
            plain = want.pop("resistor")
            lines = {k: [r for r in v if r not in plain] for k, v in lines.items()}
        assert sorted(map(sorted, filter(None, lines.values()))) == sorted(map(sorted, want.values())), lines
        assert priced == {tuple(v) for v in out[0].values()} and len(out[0]) == len(priced)

    def run(parts):
        b = _board(work, [p for _, p in parts])
        return F.bom_lines(load(b)), {tuple(x["refs"]) for x in C.estimate_cost(b, 1, store=str(work / "p.json"))["lines"]}
    P.postcondition(run, gen, holds, seeds=range(25))


def test_the_sensor_is_a_line_of_the_order_with_its_number_in_it(work):
    """The board that this was found on: three 10k and TH1. Catches: the line split in bom_lines and merged, or not told apart, in the fab's file."""
    b = _board(work, [(f"R{i}", "10k", "Resistor", {}) for i in (1, 2, 3)] + [("TH1", "10k", "Temperature dependent resistor", {"MPN": "NCP18XH103F03RB"})])
    for fab in ("jlcpcb", "generic"):
        out = F.fab_package(b, fab=fab, waive=["all"], out_dir=str(work / fab))
        with open(out["bom"], newline="", encoding="utf-8") as f:
            assert [r[:2] for r in csv.reader(f)][1:] == [["10k", "R1,R2,R3"], ["10k NCP18XH103F03RB", "TH1"]]


def test_a_line_without_the_fabs_number_says_what_its_parts_must_be(work):
    """Catches: one 0.1 % resistor among plain ones ordered as "10k", its tolerance in no column; a maker's number known on the board and not in the file; the line
    of the parts that say nothing told apart by a reference while the other, called "10k", says nothing of its 1 %; "1%" taken for said in "10k 0.1%"."""
    plain, r = {}, "Resistor"
    for parts, want in [
        ([("R1", "10k", r, {"Tolerance": "0.1 %"}), ("R2", "10k", r, plain)], {"10k 0.1%": ["R1", "R2"]}),
        ([("R1", "10k", r, {"MPN": "ERA3AEB103V"})], {"10k ERA3AEB103V": ["R1"]}),
        ([("R1", "10k", r, {"Tolerance": "1%"}), ("R2", "10k", r, {"Tolerance": "5%"}), ("R3", "10k", r, plain)], {"10k 1%": ["R1"], "10k 5%": ["R2"], "10k": ["R3"]}),
        ([("R1", "10k 0.1%", r, {"Tolerance": "1%"})], {"10k 0.1% 1%": ["R1"]}),
        ([("C1", "100n 50 V", "Capacitor", {"Voltage": "50V"})], {"100n 50 V": ["C1"]}),
        ([("R1", "10k", r, {"LCSC": "C25804", "Tolerance": "1%"})], {"10k": ["R1"]}),
        ([("R1", "10k", r, plain), ("TH1", "10k", "Thermistor", plain), ("TH2", "10k", "Thermistor", plain)], {"10k Resistor": ["R1"], "10k Thermistor": ["TH1", "TH2"]}),
    ]:
        assert {value: refs for (value, *_), refs in F.bom_lines(load(_board(work, parts))).items()} == want
