"""Parts moved by the arranging tools stand where the arithmetic says, on the saved board.

arrange_grid, align_footprints, distribute_footprints and the movers write positions that nobody looks at again before
the board is routed. A gap too many, a row spaced by the columns' pitch or an axis swapped still gives a board that
loads and passes DRC, so the places are worked out here by hand and compared with the file read afresh.
"""
from __future__ import annotations

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.app import forget, load
from kicad_mcp.pcb import board as B

R0805 = "Resistor_SMD:R_0805_2012Metric"


def _board(board, n: int = 7) -> list[str]:
    refs = [f"R{i + 1}" for i in range(n)]
    for i, r in enumerate(refs):
        B.place_footprint(board, R0805, r, "1k", 105 + 4 * i, 110 + (i * 7) % 5)
    return refs


def _at(board) -> dict:
    """{ref: (x, y, turn, on the bottom)} in mm, from the file."""
    forget(board)
    return {f.GetReference(): (f.GetPosition().x / 1e6, f.GetPosition().y / 1e6, round(f.GetOrientationDegrees() % 360, 3),
                               f.IsFlipped()) for f in load(board).GetFootprints()}


def _near(got, want, ref):
    assert all(abs(a - b) < 2e-6 for a, b in zip(got, want)), f"{ref} at {got[:2]}, should be at {want}"


def test_a_grid_runs_row_by_row_with_its_own_pitch_each_way(board):
    """Catches: rows spaced by the columns' pitch, rows and columns swapped, a column too many in a row."""
    refs = _board(board)

    def gen(rng):
        return {"refs": rng.sample(refs, rng.randint(1, 7)), "origin_x_mm": 104.0, "origin_y_mm": 103.5, "columns": rng.randint(1, 4),
                "pitch_x_mm": rng.choice([3.0, 4.5, 6.25]), "pitch_y_mm": rng.choice([2.5, 5.0, -2.0])}

    def check(c):
        before = _at(board)
        said = B.arrange_grid(board, **c)
        now = _at(board)
        for i, ref in enumerate(c["refs"]):
            row, column = divmod(i, c["columns"])
            _near(now[ref], (104.0 + column * c["pitch_x_mm"], 103.5 + row * c["pitch_y_mm"]), ref)
            assert (said[i]["x_mm"], said[i]["y_mm"]) == tuple(round(v, 4) for v in now[ref][:2]), said[i]
            assert now[ref][2:] == before[ref][2:]
        assert all(now[r] == before[r] for r in refs if r not in c["refs"]), "another part moved"
    P.for_all(gen, check, seeds=range(12))


def test_parts_are_spread_from_end_to_end_with_equal_gaps(board):
    """N parts have N - 1 gaps between them: the first stands at the start, the last at the end, the others evenly
    between, in the order given, and the other axis is left alone.
    Catches: one gap too many or too few, the axes swapped, the order given lost to the order on the board."""
    refs = _board(board)

    def gen(rng):
        return {"refs": rng.sample(refs, rng.randint(2, 7)), "axis": rng.choice("xy"),
                **rng.choice([{}, {"start_mm": 104.0, "end_mm": 131.0}, {"start_mm": 130.0, "end_mm": 106.0}, {"end_mm": 0.0}])}

    def check(c):
        for i, r in enumerate(refs):            # off any line, so that a part left where it was shows
            B.move_footprint(board, r, 105 + 4 * i + 0.3 * (i % 3), 110 + (i * 7) % 5)
        before, k = _at(board), "xy".index(c["axis"])
        B.distribute_footprints(board, **c)
        now = _at(board)
        start = c.get("start_mm", min(before[r][k] for r in c["refs"]))
        end = c.get("end_mm", max(before[r][k] for r in c["refs"]))
        for i, r in enumerate(c["refs"]):
            want = list(before[r][:2])
            want[k] = start + (end - start) * i / (len(c["refs"]) - 1)
            _near(now[r], want, r)
        assert all(now[r] == before[r] for r in refs if r not in c["refs"]), "another part moved"
    P.for_all(gen, check, seeds=range(16))


def test_parts_are_lined_up_on_the_axis_asked_for(board):
    """axis x: all get the same x (a column) and keep their y; to: the first part's place, the least, the most, the middle
    of the two, or a number. Catches: the axis taken the other way, 'min' and 'max' swapped, the board's first part
    taken for the list's."""
    refs = _board(board)

    def gen(rng):
        return {"refs": rng.sample(refs, rng.randint(1, 6)), "axis": rng.choice("xy"), "to": rng.choice(["first", "min", "max", "center", "112.5"])}

    def check(c):
        for i, r in enumerate(refs):
            B.move_footprint(board, r, 105 + 4 * i, 110 + (i * 7) % 5 + 0.25 * i)
        before, k = _at(board), "xy".index(c["axis"])
        B.align_footprints(board, **c)
        now = _at(board)
        on = [before[r][k] for r in c["refs"]]
        line = {"first": on[0], "min": min(on), "max": max(on), "center": (min(on) + max(on)) / 2, "112.5": 112.5}[c["to"]]
        for r in c["refs"]:
            want = list(before[r][:2])
            want[k] = line
            _near(now[r], want, r)
        assert all(now[r] == before[r] for r in refs if r not in c["refs"]), "another part moved"
    P.for_all(gen, check, seeds=range(20))


def test_moves_turns_and_sides_are_the_ones_asked_for(board):
    """A step is added to where the part is, a turn goes anticlockwise and is added unless absolute, and a part put on the
    bottom stays where it is. Checked by where pad 1 lands, from the footprint's own pad: with y down, a turn by a
    puts a pad at (x, y) from the middle at (x cos a + y sin a, y cos a - x sin a).
    Catches: a relative step taken as a place in one axis, a turn the wrong way round, pads mirrored on the top."""
    import math
    B.place_footprint(board, "Package_TO_SOT_SMD:SOT-23", "Q1", "FET", 120, 120)
    fp = next(f for f in load(board).GetFootprints() if f.GetReference() == "Q1")
    px, py = (v / 1e6 for v in fp.FindPadByNumber("1").GetPosition() - pcbnew.VECTOR2I(120_000_000, 120_000_000))
    model = {"at": [120.0, 120.0], "turn": 0.0}

    def gen(rng):
        return rng.choice(["to", "by", "turn", "turn to", "several"]), rng.choice([-3.5, 0.0, 2.25]), rng.choice([1.5, -4.0]), \
            rng.choice([0, 30, 90, -90, 180, 270])

    def check(c):
        op, dx, dy, deg = c
        if op == "to":
            B.move_footprint(board, "Q1", 125 + dx, 118 + dy, rotation_deg=deg)
            model.update(at=[125 + dx, 118 + dy], turn=deg)
        elif op == "by":
            B.move_footprint(board, "Q1", dx, dy, relative=True)
            model["at"] = [model["at"][0] + dx, model["at"][1] + dy]
        elif op == "several":
            B.move_footprints(board, [{"ref": "Q1", "x_mm": 122 + dx, "y_mm": 121 + dy, "rotation_deg": deg}])
            model.update(at=[122 + dx, 121 + dy], turn=deg)
        else:
            B.rotate_footprint(board, "Q1", deg, absolute=op == "turn to")
            model["turn"] = deg if op == "turn to" else model["turn"] + deg
        a = math.radians(model["turn"])
        _near(_at(board)["Q1"], model["at"], "Q1")
        q = next(f for f in load(board).GetFootprints() if f.GetReference() == "Q1").FindPadByNumber("1").GetPosition()
        want = (model["at"][0] + px * math.cos(a) + py * math.sin(a), model["at"][1] + py * math.cos(a) - px * math.sin(a))
        assert math.dist((q.x / 1e6, q.y / 1e6), want) < 1e-5, (c, model, (q.x / 1e6, q.y / 1e6), want)
        if model["at"][0] < 100 or model["at"][0] > 150 or not 100 < model["at"][1] < 140:      # not off the board for long
            B.move_footprint(board, "Q1", 120, 120)
            model["at"] = [120.0, 120.0]
    P.for_all(gen, check, seeds=range(40))
    B.set_footprint_side(board, "Q1", "bottom")
    x, y, _, flipped = _at(board)["Q1"]
    assert flipped and abs(x - model["at"][0]) + abs(y - model["at"][1]) < 1e-5, _at(board)
