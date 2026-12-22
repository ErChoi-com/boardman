"""Numbers and strings put into design files come back as they were, in our reader and in KiCad's.

Two faults: a coordinate past 100 mm lost its last decimals (100.0125 written as 100.013, so a label sat
beside its pin), and a line break in a field was written raw, which KiCad cannot load, while KiCad's own
escaped one was read as a backslash and an n.
"""
from __future__ import annotations

import ast
import json
import random
import re
from pathlib import Path

import pcbnew

from kicad_mcp import _libedit as LE
from kicad_mcp import app, custom_parts as CP, diff_pairs as DP, drawing_sheet as DS, exports as EX, image_convert as IC
from kicad_mcp import pcb_models_stackup as ST, pcb_more as PM, schematic as SC, sexpr as S, storage, sync

# every character KiCad treats specially, some it does not, and those that make up its escapes
PIECES = ["\n", "\r", "\t", '"', "\\", "\a", "\b", "\f", "\v", "\x01", "\x7f", "n", "r", "t", "x41", "101", "0", "7",
          "(", ")", " ", "a", "é", "Ω", "漢", "😀", "\u2028", "\x85", "{slash}", "${VALUE}", "%", "'"]


def _strings(n: int, seed: int = 1):
    rnd = random.Random(seed)
    yield from ("", *PIECES, "\\n", "\\\\n", "\\\n", 'end\\', '\\"', "10k\n1%", "C:\\new\\x41\\101", "\r\n")
    for _ in range(n):
        yield "".join(rnd.choices(PIECES, k=rnd.randint(1, 12)))


def test_any_string_comes_back():
    """Fails if q and parse, or the library editor's pair, are not opposites, or q leaves a line break in."""
    for s in _strings(4000):
        assert S.parse(f"(a {S.q(s)} b)") == ["a", s, "b"], repr(s)
        assert "\n" not in S.q(s) and "\r" not in S.q(s), repr(s)
        assert LE.unesc(LE.parse(f"(a {LE.atom(s)})")[1]) == s and S.parse(f"(a {LE.atom(s)})") == ["a", s], repr(s)


def test_kicad_reads_and_writes_strings_as_we_do(work):
    """Fails if KiCad takes a string we wrote for another one, writes one in a form other than q's (tools
    look for q's form in its files), or reads an escape differently from parse."""
    f = str(work / "a.kicad_pcb")
    strings = list(dict.fromkeys(s for s in _strings(300, seed=2) if s.strip()))    # KiCad saves equal texts once
    b = pcbnew.CreateEmptyBoard()
    for i, _ in enumerate(strings):
        t = pcbnew.PCB_TEXT(b)
        t.SetText(f"@{i}@")
        b.Add(t)
    assert pcbnew.SaveBoard(f, b)
    empty = Path(f).read_text(encoding="utf-8")

    def loaded(raws):
        text = re.sub(r'"@(\d+)@"', lambda m: raws[int(m[1])], empty)
        Path(f).write_bytes(text.encode("utf-8"))
        order = [int(i) for i in re.findall(r'"@(\d+)@"', empty)]
        return dict(zip(order, (d[1] for d in S.find(S.parse(text), "gr_text")))), pcbnew.LoadBoard(f)

    quoted = [S.q(s) for s in strings]
    ours, b = loaded(quoted)
    assert [ours[i] for i in range(len(strings))] == strings
    assert sorted(t.GetText() for t in b.GetDrawings()) == sorted(strings)
    assert pcbnew.SaveBoard(f, b)
    written = re.findall(r'\(gr_text ("(?:[^"\\]|\\.)*")', Path(f).read_bytes().decode("utf-8"))
    assert sorted(written) == sorted(quoted)
    raws = [r'"\a\b\f\n\r\t\v\\"', r'"\q\8\/"', r'"\x41\x4zz\x4142"', r'"\101\1012\7z"', r'"\xc3\xa9"', r'"a\\nb"', '"a\tb"']
    ours, b = loaded(raws + quoted[len(raws):])
    assert sorted(t.GetText() for t in b.GetDrawings()) == sorted(ours.values())


def test_any_coordinate_comes_back():
    """Fails if a number loses digits (at any size), gets an exponent, trailing zeros or a minus zero."""
    rnd = random.Random(3)
    form = re.compile(r"-?(0|[1-9]\d*)(\.\d*[1-9])?")
    for places, fs in ((4, (S.fmt, DS._f, IC._f)),                                          # schematic, symbol, sheet
                       (6, (lambda v: S.fmt(v, 6), PM._f, DP._f, ST._f,                     # board, rules, kicad-cli
                            lambda v: EX._num(v, "x", -2000, 2000)))):
        top = 2000 * 10 ** places
        for k in [0, 1, -1, 1000125 * 10 ** (places - 4), top, -top, *(rnd.randint(-top, top) for _ in range(20000)),
                  *(rnd.randint(-2000, 2000) for _ in range(500))]:
            for f in fs:
                text = f(k / 10 ** places)
                assert form.fullmatch(text) and text != "-0" and round(float(text) * 10 ** places) == k, (k, places, text)
    assert S.fmt(-0.00001) == "0" == S.fmt(-0.0) and S.fmt(0.1 + 0.2) == "0.3"


def test_a_label_past_100_mm_connects(project):
    """Fails if the label is written beside the pin it was placed on: the netlist then has no such net."""
    sch = project["schematic"]
    for ref, x in (("R1", 100.0125), ("R2", 99.695), ("R3", 1003.4567)):
        SC.add_symbol(sch, "Device:R", 25.4, 50.8, ref=ref)
        text = Path(sch).read_text(encoding="utf-8")      # off our grid, as a part placed in KiCad can be
        Path(sch).write_text(text.replace("(at 25.4 50.8 0)", f"(at {x} 50.8 0)"), encoding="utf-8")
        SC.label_pin(sch, f"{ref}.1", "SIG", kind="global")
    nets = {n["name"]: sorted(n["nodes"]) for n in sync._read_netlist(sch)[1]}
    assert nets.get("SIG") == [("R1", "1"), ("R2", "1"), ("R3", "1")], nets


def test_a_field_of_two_lines(project, work):
    """Fails if KiCad cannot load the schematic, or either side reads the field as something else."""
    sch = project["schematic"]
    SC.add_symbol(sch, "Device:R", 50, 50, ref="R1")
    for value in ("line 1\nline 2", 'C:\\new "x"\n\tend\\'):
        SC.set_symbol_field(sch, "R1", "Note", value)
        SC.set_symbol_field(sch, "R1", "Value", "10k\n1%")
        app.cli("sch", "erc", "--format", "json", "-o", str(work / "erc.json"), sch)
        json.loads((work / "erc.json").read_text(encoding="utf-8"))
        part = sync._read_netlist(sch)[0][0]
        assert (part["fields"]["Note"], part["value"]) == (value, "10k\n1%")
        tree = S.parse(Path(sch).read_text(encoding="utf-8"))
        r1 = S.first(tree, "symbol")
        assert SC._prop(r1, "Note") == value and SC._prop(r1, "Value") == "10k\n1%"
        SC.set_symbol_field(sch, "R1", "Value", SC._prop(r1, "Value"))      # read and set back: no change
        assert SC._prop(S.first(S.parse(Path(sch).read_text(encoding="utf-8")), "symbol"), "Value") == "10k\n1%"


def test_a_label_goes_on_the_pin_it_was_meant_for(project):
    """A symbol off the grid has its pins off the grid. Fails if a label asked for at such a pin, or a little
    beside it, misses it, or if the answer does not say where the label is and what KiCad joins it to."""
    sch = project["schematic"]
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, ref="R1", value="1k", footprint="x")
    SC.add_symbol(sch, "Device:R", 76.2, 50.8, ref="R2", value="1k", footprint="x")
    s = SC.Sch(sch)
    assert s.text.count("(at 50.8 50.8 0)") >= 1
    s.text = s.text.replace("(at 50.8 50.8 0)", "(at 51.2 51.1 0)")       # as text: the tools snap
    s.save()
    pins = {p: SC._pin_xy(SC.Sch(sch), p) for p in ("R1.1", "R1.2", "R2.1")}
    said = {"R1.1": SC.add_label(sch, "A", pins["R1.1"]["x_mm"], pins["R1.1"]["y_mm"]),
            "R1.2": SC.add_label(sch, "B", pins["R1.2"]["x_mm"] + 0.3, pins["R1.2"]["y_mm"] - 0.4),
            "R2.1": SC.add_label(sch, "C", pins["R2.1"]["x_mm"] + 0.2, pins["R2.1"]["y_mm"])}
    nets = {p: n["name"].lstrip("/") for n in sync.get_netlist(sch)["nets"] for p in n["pins"]}
    assert [nets[p] for p in said] == ["A", "B", "C"], nets
    for pin, text in said.items():
        assert f"at ({pins[pin]['x_mm']:g}, {pins[pin]['y_mm']:g}), on pin {pin}" in text, said
    SC.add_wire(sch, [[101.6, 50.8], [114.3, 50.8]])
    wire, lost = SC.add_label(sch, "W", 106.7, 50.9), SC.add_label(sch, "LOST", 140.1, 101.3)
    assert "at (106.68, 50.8), on a wire" in wire and "at (139.7, 101.6), connected to nothing" in lost, (wire, lost)


def test_a_new_symbol_keeps_its_value(project):
    """Fails if a value put into the symbol's text is read as a replacement pattern (\\n, \\1, \\g<0>)."""
    sch = project["schematic"]
    for i, value in enumerate(("10k\n1%", "a\\nb", "\\1 \\g<0> \\", 'C:\\new "x"')):
        SC.add_symbol(sch, "Device:R", 50, 50 + 12.7 * i, ref=f"R{i}", value=value, footprint=value)
        parts = {p["ref"]: p for p in sync._read_netlist(sch)[0]}
        assert (parts[f"R{i}"]["value"], parts[f"R{i}"]["footprint"]) == (value, value)


def test_no_replacement_pattern_is_built_from_text():
    """Fails if an f-string, or anything else that is not a constant or a function, is given to re.sub as the
    replacement: backslashes in it would be read a second time."""
    root, found = Path(app.__file__).parent, []
    for p in root.glob("*.py"):
        for c in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr in ("sub", "subn"):
                n = 1 if ast.unparse(c.func.value) == "re" else 0
                if len(c.args) > n and isinstance(c.args[n], (ast.JoinedStr, ast.BinOp, ast.Call)):
                    found.append(f"{p.name}:{c.lineno}: {ast.unparse(c)[:90]}")
    assert not found, found


def test_a_raw_line_break_in_a_string_is_not_written(work):
    """KiCad cannot load one. Fails if the check before every write lets it through."""
    f = work / "a.kicad_sch"
    storage.write_text(f, '(kicad_sch\n\t(a "x\\ny")\n)\n')
    for bad in ('(a "x\ny")', '(a "x\r\ny")', '(a "\\\n")'):
        try:
            storage.write_text(f, bad)
        except ValueError as e:
            assert "line break" in str(e)
        else:
            raise AssertionError(f"written: {bad!r}")


def test_a_footprint_keeps_its_nanometres(project, work):
    """Fails if create_footprint rounds pad positions to 0.1 um."""
    fp = CP.create_footprint(project["project"], "F", [{"number": "1", "x_mm": 1.234567, "y_mm": -0.000001,
                                                         "w_mm": 1.000003, "h_mm": 1}], datasheet="d")
    lib = next(work.glob("*.pretty"))
    pad = next(iter(pcbnew.FootprintLoad(str(lib), "F").Pads()))
    assert (pad.GetPosition().x, pad.GetPosition().y, pad.GetSize().x) == (1234567, -1, 1000003), fp
