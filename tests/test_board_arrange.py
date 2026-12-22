"""distribute_footprints spaces footprints evenly in the order given and moves them along that axis only, and a
refused call to it or arrange_grid moves nothing, read back from the saved board file."""
from __future__ import annotations

from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import board as B
from kicad_mcp import sexpr as S

FP = "Resistor_SMD:R_0603_1608Metric"


def _places(board) -> dict:
    """{ref: (x, y, rotation, layer)} from the file's text."""
    out = {}
    for f in S.find(S.parse(Path(board).read_text(encoding="utf-8")), "footprint"):
        ref = next(p[2] for p in S.find(f, "property") if p[1] == "Reference")
        at = [float(v) for v in S.first(f, "at")[1:]]
        out[ref] = (at[0], at[1], at[2] if len(at) > 2 else 0.0, S.first(f, "layer")[1])
    return out


def test_even_steps_in_the_order_given(work):
    """Catches: the footprints sorted by where they were instead of the order given, the last one short of the
    end (n steps for n - 1 gaps), the other coordinate, the rotation or a footprint not named changed."""
    from kicad_mcp.project import create_project

    def gen(rng):
        refs = [f"R{i}" for i in range(1, rng.randint(3, 7))]
        ends = rng.choice([(None, None), (110.0, None), (None, 171.5), (105.0, 160.0), (160.0, 105.0)])
        return {"at": {r: (round(rng.uniform(100, 180), 2), round(rng.uniform(100, 180), 2), rng.choice([0, 90, 45]),
                           rng.choice(["top", "bottom"])) for r in refs},
                "order": rng.sample(refs, rng.randint(2, len(refs))), "axis": rng.choice("xy"), "ends": ends}

    def run(c):
        run.n += 1
        board = create_project(str(work / f"b{run.n}"), "t")["board"]
        for r, (x, y, rot, side) in c["at"].items():
            B.place_footprint(board, FP, r, "1k", x, y, rot, side)
        before = _places(board)
        out = B.distribute_footprints(board, c["order"], c["axis"], *c["ends"])
        return before, out, _places(board)

    run.n = 0

    def holds(c, res):
        before, out, after = res
        i, order = "xy".index(c["axis"]), c["order"]
        was = [before[r][i] for r in order]
        start, end = (e if e is not None else pick(was) for e, pick in zip(c["ends"], (min, max)))
        for k, r in enumerate(order):
            want = list(before[r])
            want[i] = start + (end - start) * k / (len(order) - 1)
            assert all(abs(a - b) < 1e-3 for a, b in zip(after[r][:3], want)) and after[r][3] == want[3], (r, after[r], want)
            assert (out[k]["ref"], out[k]["x_mm"], out[k]["y_mm"]) == (r, round(after[r][0], 4), round(after[r][1], 4)), out[k]
        assert {r: p for r, p in after.items() if r not in order} == {r: p for r, p in before.items() if r not in order}

    P.postcondition(run, gen, holds, seeds=range(20))


def test_refused_calls_move_nothing(board):
    """Catches: a locked footprint moved, or the ones before it moved and saved."""
    from kicad_mcp.board import set_footprint_locked
    for i, x in enumerate((110, 113, 140)):
        B.place_footprint(board, FP, f"R{i + 1}", "1k", x, 120)
    set_footprint_locked(board, "R3", True)
    before = _places(board)
    for refs, kw in ((["R1", "R2", "R3"], {}), (["R1"], {}), ([], {}), (["R1", "R9"], {}),
                     (["R1", "R2"], {"start_mm": float("nan")}), (["R1", "R2"], {"end_mm": 1e9})):
        try:
            B.distribute_footprints(board, refs, "x", **kw)
        except (ValueError, KeyError, PermissionError):
            assert _places(board) == before, (refs, kw)
        else:
            raise AssertionError(f"distribute_footprints({refs}, {kw}) accepted")


def test_an_axis_other_than_x_or_y_is_refused(board):
    """Catches: any other axis ('X', 'diagonal') taken as y, the footprints silently moved the wrong way."""
    for i, (x, y) in enumerate(((110, 120), (113, 130), (140, 170))):
        B.place_footprint(board, FP, f"R{i + 1}", "1k", x, y)
    before = _places(board)
    for axis in ("X", "z", "diagonal", "", None):
        for tool in (B.distribute_footprints, B.align_footprints):
            try:
                tool(board, ["R1", "R3", "R2"], axis)
            except ValueError as e:
                assert "'x' or 'y'" in str(e), e
            else:
                raise AssertionError(f"{tool.__name__} accepted axis {axis!r}")
            assert _places(board) == before, (tool.__name__, axis)


def test_a_part_named_twice_is_refused(board):
    """Catches: a part listed twice given two places: it lands on the last, the first stays empty."""
    for i, (x, y) in enumerate(((110, 120), (113, 130), (140, 170))):
        B.place_footprint(board, FP, f"R{i + 1}", "1k", x, y)
    before = _places(board)
    calls = {"distribute_footprints": lambda refs: B.distribute_footprints(board, refs, "x"),
             "arrange_grid": lambda refs: B.arrange_grid(board, refs, 100, 100, 10, 10, 2)}
    for name, call in calls.items():
        for refs in (["R1", "R1", "R2"], ["R1", "R2", "R3", "R1"], ["R2", "R2"]):
            try:
                call(refs)
            except ValueError as e:
                assert "twice" in str(e) and refs[-1 if refs[0] != refs[1] else 0] in str(e), e
            else:
                raise AssertionError(f"{name} accepted {refs}")
            assert _places(board) == before, (name, refs)
