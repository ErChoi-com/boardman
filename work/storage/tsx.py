"""sexpr.py reads and splices KiCad files: what it writes it reads back, and the spans it cuts are whole
expressions, whatever brackets, quotes and backslashes the strings in them hold.

Every schematic edit goes through these few functions, and until now only whole tools were tested, on
files whose strings are tame: a block that ends one bracket early corrupts a file for good.
"""
from __future__ import annotations

from quality import properties as P

from kicad_mcp import sexpr as S

HARD = ["", " ", "(", ")", "((", '"', '\\"', "\\", "a\\", "a b", ") (x", "é🙂", "R1", "0.1", '\\\\"', "(at 1 2)"]


def _tree(rng, depth=0):
    """[head, atom / string / list ...]; strings from HARD, bare atoms as Sym."""
    out = [S.Sym(rng.choice(["at", "uuid", "property", "pts", "x"]))]
    for _ in range(rng.randint(0, 4)):
        roll = rng.random()
        out.append(_tree(rng, depth + 1) if roll < 0.4 and depth < 4 else
                   rng.choice(HARD) if roll < 0.75 else S.Sym(rng.choice(["yes", "-1.27", "F.Cu", "a\\b"])))
    return out


def _text(node, rng) -> str:
    """node as KiCad writes it, with random space between the parts."""
    if isinstance(node, list):
        gap = lambda: rng.choice([" ", "\n\t", "  "])  # noqa: E731
        return "(" + gap().join(_text(n, rng) for n in node) + rng.choice(["", " ", "\n"]) + ")"
    return str(node) if isinstance(node, S.Sym) else S.q(node)


def _case(rng):
    t = _tree(rng)
    return {"tree": t, "text": _text(t, rng), "before": rng.choice(["", "(a) ", " \n"]), "after": rng.choice(["", ")", ' "('])}


def test_what_is_written_reads_back():
    """Catches: an escaped quote or backslash read as something else, a string mistaken for a bare atom
    (or the other way round), a bracket inside a string ending the list."""
    def kinds(n):
        return [kinds(c) for c in n] if isinstance(n, list) else (type(n), str(n))

    P.for_all(_case, lambda c: kinds(S.parse(c["text"])) == kinds(c["tree"]), seeds=range(400))
    assert S.parse("(a) (b 1)") == [["a"], ["b", "1"]] and S.parse(' (a "x") \n') == ["a", "x"]


def test_unreadable_text_is_refused():
    """Catches: a string cut off at the end of the file read as if nothing were wrong."""
    for bad in ('(a "b)', '(a "b\\")', '"'):
        try:
            got = S.parse(bad)
        except ValueError as e:
            assert "parse error at" in str(e), e
        else:
            raise AssertionError(f"{bad!r} read as {got!r}")
    for bad in ("(a (b)", '(a ")"', "("):
        try:
            got = S.block_end(bad, 0)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} ends at {got}")


def test_a_block_ends_where_its_expression_does():
    """Catches: a bracket in a string counted, an escaped quote taken for the string's end, the end one off."""
    P.for_all(_case, lambda c: S.block_end(c["before"] + c["text"] + c["after"], len(c["before"]))
              == len(c["before"] + c["text"]), seeds=range(400))


def test_top_level_blocks_are_the_direct_children():
    """Each span is one direct child with that head, in order, none missing, from any start; a name the head
    begins (`at` for `attr`) is another head. Catches: grandchildren returned, the scan running on past the
    container into the next expression."""
    def f(c):
        text = c["before"] + c["text"] + "(x (at 9))"
        return [[S.parse(text[a:b]) for a, b in S.top_level_blocks(text, h, len(c["before"]))] for h in ("at", "x", "uuid")]

    P.matches_reference(f, lambda c: [S.find(c["tree"], h) for h in ("at", "x", "uuid")], _case, seeds=range(400))
    text = "(s (attr 1) (at 2) (at) (at(b)))"
    assert [text[a:b] for a, b in S.top_level_blocks(text, "at")] == ["(at 2)", "(at)"]


def test_walk_find_and_first():
    """Catches: a nested match skipped or given twice, find descending, first of none raising."""
    t = S.parse('(x (x 1) (y (x 2) x) "x" (x 3 (x 4)))')
    assert [n[1] for n in S.walk(t, "x")][1:] == ["1", "2", "3", "4"] and len(list(S.walk(t, "x"))) == 5
    assert [n[1] for n in S.find(t, "x")] == ["1", "3"] and S.first(t, "x") == ["x", "1"]
    assert S.first(t, "z") is None and S.find(t, "z") == [] and S.find([[]], "x") == []


def test_numbers_are_written_as_kicad_writes_them():
    """Catches: a trailing zero or -0 (KiCad then shows a change), rounding to other than 4 places."""
    assert [S.fmt(v) for v in (1, 2.50, -0.00001, 0, 1.27, 99.99994, 0.00016, -12.7)] == \
        ["1", "2.5", "0", "0", "1.27", "99.9999", "0.0002", "-12.7"]
