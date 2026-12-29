"""parse_again, block_end and top_level_blocks read a KiCad file exactly as parse does, however often it changes.

Why: drawing a schematic read the whole sheet again for each symbol, pin and wire (over half of the 97 s that a
46-part board took). The trees are now kept between edits. That goes wrong in two ways: a caller's change to its tree
shows up in the next caller's, or an edited file is answered with what it said before.
"""
from __future__ import annotations

from quality import properties as P

from kicad_mcp.kicad import sexpr as S

TEXT = ('(kicad_sch\n\t(version 20250114)\n\t(paper "A4")\n\t(lib_symbols\n\t\t(symbol "a:(b" (pin "x)y"))\n\t)\n'
        '\t(symbol (at 1 2) (property "V" "say \\"(\\" now"))\n\t(wire (pts (xy 0 0) (xy 1 1)))\n\t(symbol (at 3 4))\n)\n')
LONG = TEXT.replace("(wire", "(text " + '"' + "z" * 30000 + '")\n\t(wire')       # past the size read item by item


def test_the_tree_is_the_same_and_keeps_quoted_and_bare_apart():
    for text in (TEXT, LONG, LONG.replace("(kicad_sch", "(kicad_sch bare "), "(a)", '(a "b" c)'):
        one, two = S.parse(text), S.parse_again(text)
        assert one == two
        kinds = lambda t: [kinds(c) if isinstance(c, list) else type(c) for c in t]  # noqa: E731
        assert kinds(one) == kinds(two)


def test_a_change_to_one_tree_reaches_no_other():
    for text in (TEXT, LONG):
        S.first(S.parse_again(text), "paper")[1] = "A0"
        S.first(S.parse_again(text), "lib_symbols").clear()
        assert S.parse_again(text) == S.parse(text)


def test_an_edited_text_is_read_as_edited():
    for text in (TEXT, LONG):
        S.parse_again(text)
        assert S.first(S.parse_again(text.replace('"A4"', '"A3"')), "paper")[1] == "A3"


def test_blocks_ignore_brackets_inside_strings():
    for text in (TEXT, LONG):
        got = [text[a:b] for a, b in S.top_level_blocks(text, "symbol")]
        assert [S.parse(g)[1][1] for g in got] == ["1", "3"]       # not the one inside lib_symbols
        i = text.index("(lib_symbols")
        assert text[i:S.block_end(text, i)].endswith('(pin "x)y"))\n\t)')
        assert [S.parse(text[a:b])[1] for a, b in S.top_level_blocks(text, "symbol", i)] == ["a:(b"]


def test_an_unclosed_block_is_an_error():
    for bad in ("(a (b)", '(a ")'):
        try:
            S.block_end(bad, 0)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} was taken as whole")


def test_kicad_reads_back_the_field_that_was_written(work):
    """Any text in a field, backslashes and quotes too, by KiCad's own netlist. Fails if one is not escaped in the file:
    KiCad then reads C:\\new as C:, a line end and ew, or refuses the sheet."""
    from kicad_mcp.design.project import create_project
    from kicad_mcp.sch.netlist import read as read_netlist
    from kicad_mcp.sch import schematic as SC
    sch = create_project(str(work / "p"), "t")["schematic"]
    SC.add_symbol(sch, "Device:R", 101.6, 101.6, ref="R1")

    def f(text):
        SC.set_symbol_field(sch, "R1", "Note", text)
        return read_netlist(sch)[0][0]["fields"]["Note"]

    P.matches_reference(f, lambda text: text, lambda rng: "x" + "".join(rng.choice(["\\", "\\n", '"', "(", ")", " ", "a", "7", "Ω"])
                                                                  for _ in range(rng.randrange(1, 9))) + "x", seeds=range(12))
