"""All connections planned at once (core/together.py), and room made between tracks once they are down (v2/room.py).

Why: the router laid one connection after the other, each only where nothing stood yet. A flight controller ended with 4 of 374 connections open
after 39 minutes, though the board had room for all of them: whoever had come first stood in the way. With tracks that may lie across each other at
a price that rises from round to round it closes in 4 minutes. These tests fail if that stops finding a way that asks for several tracks to move
at once, leaves anything illegal behind, moves what is fixed, or gives another board with a compiler than without one."""
from __future__ import annotations

import math
import time
from pathlib import Path
from types import SimpleNamespace

import pcbnew
from pytest import fixture

from kicad_mcp.app import forget, load
from kicad_mcp.pcb import board as B, pcb_extra, routing as R
from kicad_mcp._copper.pcb.core import native
from kicad_mcp._copper.pcb.guided import session
from kicad_mcp._copper.pcb.core import pieces, together, way, window
from kicad_mcp._copper.pcb.v2 import engine, power, room
from kicad_mcp._copper.pcb.v2.constraints import Stackup
from kicad_mcp._copper.pcb.core.types import Budget, Score
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.pcb.guided_route import _pr, route_board
from kicad_mcp._copper.project import Project

PLAN = {"global": {"time_budget_s": 20}}


@fixture
def crowded(board):
    """Two rows of eight parts, 3 mm apart, whose connections all cross: part i of one row to part 5 i mod 8 of the other, on two layers,
    with a wall between the rows that leaves a gap of 7 mm."""
    for i in range(8):
        B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", f"R{i}", "1k", 114 + 3 * i, 108, rotation_deg=90)
        B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", f"C{i}", "1k", 114 + 3 * i, 132, rotation_deg=90)
    for i in range(8):
        R.assign_net(board, f"N{i}", [f"R{i}.1", f"C{5 * i % 8}.2"])
        R.assign_net(board, f"M{i}", [f"R{i}.2", f"C{3 * i % 8}.1"])
    pcb_extra.add_keepout(board, [[101, 119], [121, 119], [121, 121], [101, 121]], layers=["F.Cu", "B.Cu"])
    pcb_extra.add_keepout(board, [[125, 119], [149, 119], [149, 121], [125, 121]], layers=["F.Cu", "B.Cu"])
    return board


def _at(board, monkeypatch, stage, do):
    """What do(ctx) gives when the engine comes to this stage on the board."""
    class Stop(BaseException):
        pass
    got, real = [], engine._Run.stage

    def stage_(self, name, fn, budget, gate):
        if name == stage:
            got.append(do(self.ctx))
            raise Stop
        return real(self, name, fn, budget, gate)
    with monkeypatch.context() as m:
        m.setattr(engine._Run, "stage", stage_)
        m.setattr(engine, "STRICT", True)
        try:
            session.route(Project.from_board(Path(board)), plan=PLAN)
        except Stop:
            pass
    forget(board)
    return got[0]


def _open(ctx) -> int:
    return sum(ctx.state.status(c.idx) != "routed" for c in ctx.conns if not pieces.is_open(c.b))



def test_a_connection_that_stays_stuck_looks_further_to_the_side(board, monkeypatch):
    """A wall with a gap for two of eight tracks straight ahead and a wide one 22 mm to the side. The search looked 5 mm to the side and further only
    when it found no way at all; but here a way across the others is always found. An old interface card with room along its edge ended with 16 of
    153 connections open for that, and 0 with this."""
    for i in range(4):
        B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", f"R{i}", "1k", 110 + 2 * i, 108, rotation_deg=90)
        B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", f"C{i}", "1k", 110 + 2 * i, 132, rotation_deg=90)
        R.assign_net(board, f"N{i}", [f"R{i}.1", f"C{i}.2"])
        R.assign_net(board, f"M{i}", [f"R{i}.2", f"C{i}.1"])
    for x0, x1 in ((101, 112.7), (113.7, 135), (141, 149)):
        pcb_extra.add_keepout(board, [[x0, 119], [x1, 119], [x1, 121], [x0, 121]], layers=["F.Cu", "B.Cu"])

    def do(ctx):
        rep = together.run(ctx, Budget(6_000_000))
        assert not [p for p in ctx.state.pieces() if ctx.oracle.piece_ok(p)]
        return rep.data["after"]
    assert _at(board, monkeypatch, "detail", do) == 0
    monkeypatch.setattr(together, "STALL", 999)
    assert _at(board, monkeypatch, "detail", do) >= 2


def test_tracks_that_cross_sort_themselves_out(crowded, monkeypatch):
    """From nothing: all sixteen planned at once. What is left at the end is legal, copper that is fixed has not moved, and twice is the same twice."""
    def do(ctx):
        fixed = ctx.state.add(net="N0", conn=-1, kind="seg", layer=0, x1=105, y1=105, x2=106, y2=105, w=0.2, stage="escape", protected=True)
        rep = together.run(ctx, Budget(4_000_000))
        assert not [p for p in ctx.state.pieces() if ctx.oracle.piece_ok(p)] and ctx.state.piece(fixed.id) == fixed
        assert rep.data["before"] == 16 and rep.data["after"] == _open(ctx) == 16 - rep.routed and not ctx.history.get("points")
        return rep.data, [(p.net, p.layer, p.x1, p.y1, p.x2, p.y2) for p in ctx.state.pieces()]
    first = _at(crowded, monkeypatch, "detail", do)
    assert first[0]["after"] <= 3 and first == _at(crowded, monkeypatch, "detail", do), first[0]


def test_tracks_pack_as_close_as_the_rule_allows(board, monkeypatch):
    """Tracks 0.2 mm wide and 0.2 mm apart on a grid of 0.1 mm: beside one, the next free cell is 0.4 mm from its middle, not 0.5."""
    B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", "R1", "1k", 110, 110)
    B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", "R2", "1k", 140, 110)
    R.assign_net(board, "A", ["R1.2", "R2.1"])

    def do(ctx):
        c = ctx.conns[0]
        x, y = 115.0, round(c.a.y + 5, 6)
        ctx.state.add(net="", conn=-1, kind="seg", layer=0, x1=x, y1=y, x2=x + 20, y2=y, w=0.2, stage="detail")
        out = []
        for lib in (native.lib, lambda: None):
            with monkeypatch.context() as m:
                m.setattr(native, "lib", lib)
                window.clear_cache()
                w = window.build(ctx, c, (x - 1, y - 2, x + 20, y + 2), width=0.2, pitch=0.1)
                col = round((x + 10 - w.grid.x0) / 0.1)
                free = [w.grid.y0 + iy * 0.1 for iy in range(w.grid.H) if not w.cm.occ[iy * w.grid.W + col]]
                out.append(min(abs(v - y) for v in free))
        return out
    assert all(math.isclose(v, 0.4, abs_tol=1e-3) for v in _at(board, monkeypatch, "detail", do))


def test_fine_pins_can_be_left_in_a_wide_window(crowded, monkeypatch):
    """A window over half a board took a grid of 0.3 mm to stay small. Between a USB socket's pins no cell was free on it, so a net there had no
    start, and the wider the search looked the surer it failed."""
    def do(ctx):
        return window.choose_pitch(ctx.board, (100, 100, 160, 140), 0.127, 0.127, 4)[0]
    assert _at(crowded, monkeypatch, "detail", do) <= 0.127


def test_a_pin_that_its_nets_other_track_runs_across_is_joined(monkeypatch):
    """All cells to start from were cells to arrive at too, so there was nothing to start from and the net stayed open, touching itself."""
    monkeypatch.setattr(way, "_term_cells", lambda ctx, conn, win, term, *a: {5: (0.0, "pin")} if term == "a" else {9: (0.0, "far")})
    monkeypatch.setattr(way, "_sides", lambda ctx, conn: ([], [], ()))
    monkeypatch.setattr(way, "_tee_cells", lambda win, lays, soft, segs, vias, tgt: tgt.update({4: "track", 5: "track", 6: "track"}))
    conn = SimpleNamespace(a="a", b="b", net="N", tree_target=True)
    sources, _from, targets, _hit = way._ends(SimpleNamespace(board=SimpleNamespace(clusters=None, layers=())), conn, None, 0.2, (0,), False, False)
    assert sources == {5: 0.0} and sorted(targets) == [4, 6, 9]


def test_a_window_is_the_same_with_and_without_a_compiler(crowded, monkeypatch):
    """Routed copper of every kind, a spot fought over, a price on being near: each cell's owner and price."""
    def do(ctx):
        together.run(ctx, Budget(1_000_000))
        ctx.history["points"] = [(125.0, 110.0, 1.0, 0.5, 0), (130.0, 125.0, 2.0, 0.25, None)]
        seen = []
        for near in (False, True):
            if near:
                ctx.history["aim"] = room.aim(ctx, 0.2)
            for c in ctx.conns[:4]:
                for soft in (False, True):
                    both = []
                    for lib in (native.lib, lambda: None):
                        with monkeypatch.context() as m:
                            m.setattr(native, "lib", lib)
                            window.clear_cache()
                            w = window.build(ctx, c, (110, 105, 140, 135), width=c.width, soft=soft)
                            both.append([list(a) for a in (w.cm.occ, w.owner, w.cm.vocc, w.vowner, w.hist, w.cmul or [])])
                    assert both[0] == both[1]
                    seen.append(sum(map(bool, both[0][1])))
        return seen
    assert min(_at(crowded, monkeypatch, "detail", do)) > 100


def test_the_gap_to_aim_for_follows_from_the_height_over_the_plane(crowded, monkeypatch):
    """Where the field shared with a neighbour is down to COUPLED: 1 / (1 + (D/H)^2); a thin board packs closer. And the pass makes room without a
    via more, with every connection still whole."""
    def do(ctx):
        ctx.board.nets["N0"].has_pour, ctx.board.nets["N0"].pour_layers = True, [1]
        gaps = []
        for h in (0.1, 0.2):
            ctx.x.cons_env = {"stack": Stackup([("cu", 0.035, None), ("di", h, 4.5), ("cu", 0.035, None)])}
            gaps.append(room.aim(ctx, 0.2)[0])
        ctx.board.nets["N0"].has_pour, ctx.board.nets["N0"].pour_layers = False, []
        ctx.x.cons_env = None
        together.run(ctx, Budget(4_000_000))
        was, whole = ctx.state.score(), [c.idx for c in ctx.conns if ctx.state.status(c.idx) == "routed"]
        out = room.run(ctx, Budget(4_000_000))
        assert out.data["laid_again"] and ctx.state.score().vias <= was.vias and all(ctx.state.connected(i) for i in whole)
        assert not [p for p in ctx.state.pieces() if ctx.oracle.piece_ok(p)] and "aim" not in ctx.history
        return gaps
    thin, thick = _at(crowded, monkeypatch, "detail", do)
    for h, steps in ((0.1, thin), (0.2, thick)):
        gap = steps[0][0]
        assert math.isclose(1 / (1 + ((gap + 0.2) / h) ** 2), room.COUPLED, rel_tol=0.02), steps
        assert [g for g, _ in steps] == sorted((g for g, _ in steps), reverse=True)


def test_a_nanometre_does_not_throw_a_clean_up_away():
    """A sum of narrow stretches came out 1 nm longer, and a pass that had taken out 261 bends and 9 mm was undone as worse."""
    was = Score(0, 1, 0, 33.261358, 362, 1986.896, 1240)
    assert Score(0, 1, 0, 33.261359, 362, 1977.719, 979).longer_only(was, 0.0)
    assert not Score(0, 1, 0, 33.27, 362, 1977.719, 979).longer_only(was, 0.0)
    assert not Score(0, 1, 0, 33.261358, 362, 1988.0, 979).longer_only(was, 1.0) and Score(0, 0, 0, 40.0, 400, 2500.0, 0).longer_only(was, 0.0)


def test_a_ground_pads_way_to_its_via_is_as_broad_as_the_two(board):
    """0.8 mm of pad joined its via through a track as thin as a signal's: more resistance and inductance than the via itself."""
    R.set_copper_layers(board, 4)
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 110)
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R2", "1k", 135, 125)
    R.assign_net(board, "GND", ["R1.1", "R2.1"])
    R.assign_net(board, "A", ["R1.2", "R2.2"])
    R.add_zone(board, "GND", layer="In1.Cu", fill=True)
    assert route_board(board, plan=PLAN)["failed"] == []
    ground = [t for t in load(board).GetTracks() if t.GetNetname() == "GND"]
    vias = [t for t in ground if t.Type() == pcbnew.PCB_VIA_T]
    stubs = [t.GetWidth() for t in ground if t.Type() != pcbnew.PCB_VIA_T]
    assert len(vias) == 2 and stubs and min(stubs) >= vias[0].GetWidth(pcbnew.F_Cu), stubs


def test_a_search_leaves_nothing_of_itself_in_memory(crowded):
    """Each search kept its whole board alive in the cache of its own windows: a large board's 14 searches took 12 GB, and the computer stopped it."""
    import gc
    for _ in range(2):
        session.route(Project.from_board(Path(crowded)), plan={"global": {"time_budget_s": 5}}, dry_run=True)
    gc.collect()
    assert not [o for o in gc.get_objects() if type(o).__name__ == "Oracle"] and not window._CACHES and not window._STILL


def test_a_supply_vias_ways_are_kept_free_once(board, monkeypatch):
    """Back to a board as it was: the ways round its vias stand as before, and none of those of the vias that were tried in between."""
    R.set_copper_layers(board, 4)
    for i in range(4):
        B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", f"R{i}", "1k", 110 + 8 * i, 115)
    R.assign_net(board, "GND", [f"R{i}.1" for i in range(4)])
    R.assign_net(board, "A", [f"R{i}.2" for i in range(4)])
    R.add_zone(board, "GND", layer="In1.Cu", fill=True)

    def do(ctx):
        book, was = ctx.history["power"], ctx.state.snapshot()
        kept, softs = ctx.others.save(ctx), len(book["spokes"])
        a, b = (book["dogbones"][n] for n in sorted(kept)[-2:])
        b["shares"] = sorted(kept)[-2]              # (as if one hung on the other's via)
        kept = ctx.others.save(ctx)
        for pad in [p for p in ctx.board.pads if p.name in sorted(kept)[:3]]:
            rec = book["dogbones"][pad.name]
            assert ctx.others.lift(ctx, [rec["pieces"][-1]])
            assert power.place_dogbone(ctx, pad, exclude=frozenset({tuple(rec["site"])}))
        ctx.state.restore(was)
        ctx.others.back(ctx, kept)
        now = book["dogbones"]
        assert {k: r["site"] for k, r in now.items()} == {k: r["site"] for k, (r, _) in kept.items()}
        held = [i for r in now.values() for i in r["spokes"]]
        assert sorted(held) == sorted(i for i in book["spokes"] if i in held) and len(held) == len(book["spokes"]) == softs     # each via has its own
        assert b["shares"] == sorted(kept)[-2]
        return softs
    assert _at(board, monkeypatch, "detail", do) > 0


def test_the_vias_of_other_supply_pads_move_over_for_one_that_has_no_place(board, monkeypatch):
    """Three pads for three places: the first takes the second's, the second the third's, and the third found none, though each could have its
    own. An FPGA's supply pins stayed cut off that way from the very first step on, 14 of them."""
    R.set_copper_layers(board, 4)
    for i in range(3):
        B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", f"R{i}", "1k", 115 + 3 * i, 115, rotation_deg=90)
    R.assign_net(board, "GND", [f"R{i}.1" for i in range(3)])
    R.assign_net(board, "A", [f"R{i}.2" for i in range(3)])
    R.add_zone(board, "GND", layer="In1.Cu", fill=True)
    places = [(113.0, 117.0), (116.4, 117.0), (119.2, 117.0)]       # each nearest to the pad before its own
    may = {"R0.1": (1, 0), "R1.1": (2, 1), "R2.1": (2,)}
    monkeypatch.setattr(power, "_share_via", lambda *a: None)
    monkeypatch.setattr(power, "dogbone_candidates", lambda pad, via, clearance: [(places[i], places[i]) for i in may[pad.name]])
    assert _at(board, monkeypatch, "detail", lambda ctx: {k: r["site"] for k, r in ctx.history["power"]["dogbones"].items()}) == {
        f"R{i}.1": places[i] for i in range(3)}


def test_a_gap_wider_than_every_rule_is_seen_wherever_it_lies(board, monkeypatch):
    """Two tracks 0.9 mm apart, moved over the board in steps that no search square fits: always nearer than the 0.95 mm asked about, never than 0.85."""
    B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", "R1", "1k", 110, 110)
    B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", "R2", "1k", 140, 110)
    R.assign_net(board, "A", ["R1.2", "R2.1"])

    def do(ctx):
        out = []
        for k in range(10):
            y = 115 + 0.13 * k
            p = ctx.state.add(net="", conn=-1, kind="seg", layer=0, x1=115, y1=y, x2=125, y2=y, w=0.2, stage="detail")
            out.append([ctx.oracle.seg_ok(0, 115, y + 1.1, 125, y + 1.1, 0.2, "A", clearance=g) is None for g in (0.85, 0.95)])
            ctx.state.remove(p.id)
        return out
    assert _at(board, monkeypatch, "detail", do) == [[True, False]] * 10


def test_a_long_way_round_is_laid_again_through_a_gap_the_usual_grid_misses(board, monkeypatch):
    """What had to go round while others were in the way kept its way when they had gone: a drone's 0.1 mm line was 64 mm long with four vias, where
    38 mm with two would do. Most such gaps have no line of the usual grid in them, so on that one it stayed at 62. What hangs on the old way comes along."""
    for ref, x, y in (("R1", 110, 120), ("R2", 130, 120), ("R3", 128, 133)):
        B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", ref, "1k", x, y)
    R.assign_net(board, "N", ["R1.2", "R2.1", "R3.1"])
    at = {r: tuple(c / 1e6 for c in load(board).FindFootprintByReference(r).FindPadByNumber(n).GetPosition()) for r, n in (("R1", "2"), ("R2", "1"), ("R3", "1"))}
    y = at["R1"][1] + 1.1              # a gap just wide enough for a 0.2 mm track, between two lines of the 0.1 mm grid
    for y0, y1 in ((101, y - 0.14), (y + 0.14, 136)):
        pcb_extra.add_keepout(board, [[119, y0], [119.5, y0], [119.5, y1], [119, y1]], layers=["F.Cu", "B.Cu"])

    def do(ctx):
        st = ctx.state
        far = next(c for c in ctx.conns if {c.a.pad, c.b.pad} == {"R1.2", "R2.1"})
        other = next(c for c in ctx.conns if c is not far)
        (x1, y1), (x2, y2), (x3, y3) = at["R1"], at["R2"], at["R3"]
        for c, pts in ((far, [(x1, y1), (x1 + 2, y1), (x1 + 2, 137), (125, 137), (125, y2), (x2, y2)]), (other, [(125, y3 - 2), (x3, y3 - 2), (x3, y3)])):
            for a, z in zip(pts, pts[1:]):
                st.add(net="N", conn=c.idx, kind="seg", layer=0, x1=a[0], y1=a[1], x2=z[0], y2=z[1], w=0.2, stage="detail")
            st.set_status(c.idx, "routed")
        assert st.connected(far.idx) and st.connected(other.idx)
        rep = room.shorter(ctx, Budget(20_000_000))
        assert not [p for p in st.pieces() if ctx.oracle.piece_ok(p)] and _open(ctx) == 0 and all(st.connected(c.idx) for c in ctx.conns)
        return rep.data, sum(p.length for p in st.pieces(conn=far.idx))
    data, mm = _at(board, monkeypatch, "detail", do)
    assert data["laid_again"] >= 1 and data["saved_mm"] > 20 and mm < 20, (data, mm)
    monkeypatch.setattr(room, "FINER", 1.0)
    assert _at(board, monkeypatch, "detail", do)[1] > 40


def test_the_same_board_gives_the_same_file(crowded, tmp_path):
    """Two processes, each with its own order of Python's sets: the saved boards are the same byte for byte, the tracks' labels too. KiCad draws
    those at random and orders a saved board's tracks by them, so the next step met them in another order each time."""
    import os
    import subprocess
    import sys
    # KiCad's Windows python ignores PYTHONPATH, so the child finds the package itself (and takes an order of its own each time)
    code = (f"import sys; sys.path.insert(0, {str(Path(together.__file__).parents[4])!r}); from kicad_mcp.pcb.guided_route import route_board as r; "
            f"r({str(crowded)!r}, plan={PLAN!r})")
    was, got = Path(crowded).read_bytes(), []
    for order in ("1", "2"):
        Path(crowded).write_bytes(was)
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "PYTHONHASHSEED": order})
        assert not done.returncode, done.stderr[-2000:]
        got.append(Path(crowded).read_bytes())
    assert got[0] == got[1] and got[0].count(b"(segment") > 30


def test_when_the_time_is_up_the_best_board_so_far_is_there(crowded, monkeypatch):
    """Routers have to end when they are told to: on boards of 450 to 590 connections this one ran past half an hour and was stopped with nothing
    saved. The clock only says where to stop: up to there it is the same search."""
    was = Path(crowded).read_bytes()

    def routed(limit):
        Path(crowded).write_bytes(was)
        forget(crowded)
        out = route_board(crowded, plan=PLAN, time_limit_s=limit)
        forget(crowded)
        return out, Path(crowded).read_bytes()
    whole, free = routed(None)
    assert routed(10_000)[1] == free and "time_limit" not in whole
    rounds = []
    monkeypatch.setattr(together, "_clashes", lambda ctx, idxs, f=together._clashes: (rounds.append(1), len(rounds) > 20 and setattr(Budget, "stop_at", 0.0), f(ctx, idxs))[-1])
    cut, _board = routed(10_000)
    assert Budget.stop_at is None and cut["time_limit"]["seconds"] == 10_000 and cut["written"]
    assert 0 < cut["routed"] < cut["total"] and cut["failed"] and not cut["drc"]["errors"], cut
    assert cut["routed"] <= whole["routed"]


def test_the_planning_leaves_the_steps_after_it_half_of_the_time(crowded, monkeypatch):
    """With more work allowed, a board of 745 connections spent 28 of its 30 minutes on planning all of them together, and 105 stayed open where it
    had been 89."""
    seen, run = [], together.run

    def timed(ctx, budget, *a, **k):
        seen.append(Budget.stop_at - time.monotonic())
        return run(ctx, budget, *a, **k)
    monkeypatch.setattr(together, "run", timed)
    route_board(crowded, plan=PLAN, time_limit_s=10_000)
    assert seen and all(4_000 < s <= 5_000 for s in seen), seen
    assert Budget.stop_at is None


def test_a_board_is_checked_once_in_each_state(board, monkeypatch):
    """KiCad's check takes 5 to 10 seconds on a large board, and four fifths of a run went by waiting for it: it was asked about the same file again."""
    from kicad_mcp._copper.pcb import board as kicads
    asked, real = [], kicads.env.run
    monkeypatch.setattr(kicads.env, "run", lambda args, **k: (asked.append(args[1]), real(args, **k))[-1])
    pcb = Path(board)
    first = kicads.report(pcb)
    copy = pcb.with_name("copy.kicad_pcb")
    copy.write_bytes(pcb.read_bytes())
    copy.with_suffix(".kicad_pro").write_bytes(pcb.with_suffix(".kicad_pro").read_bytes())
    assert kicads.report(copy)["violations"] == first["violations"] and asked == ["drc"]
    B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", "R1", "1k", 110, 110)
    B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", "R2", "1k", 110, 110)
    assert len(kicads.report(pcb)["violations"]) > len(first["violations"]) and asked == ["drc", "drc"]


def test_a_way_round_a_long_forbidden_area_is_found(board):
    """A search looks as far to the side as a via is worth, 5 mm, and nothing could be taken up here: the clock line stayed open."""
    for ref, x in (("R1", 110), ("R2", 125)):
        B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", ref, "1k", x, 120)
    R.assign_net(board, "S", ["R1.2", "R2.1"])
    out = route_board(board, plan={"global": {"time_budget_s": 10}, "regions": [{"rect": [116, 108, 118, 134], "forbid": True}]})
    assert not out["failed"] and out["nets"]["S"][0] > 25 and not out["drc"]["errors"], out


def test_a_no_tracks_frame_along_the_edge_leaves_the_middle_open(board):
    """A forbidden area drawn as a frame closes the frame and nothing else, and so does a mask opening drawn as
    one. Read by its outline alone it closed the whole board: not one connection of a 745-connection board was
    laid."""
    import pcbnew as P
    from kicad_mcp._copper.pcb import boardfile
    from kicad_mcp._copper.pcb.core.board import Board
    for ref, x in (("R1", 110), ("R2", 140)):
        B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, 120)
    R.assign_net(board, "A", ["R1.2", "R2.1"])
    b = P.LoadBoard(board)
    pt = lambda x, y: P.VECTOR2I(P.FromMM(x), P.FromMM(y))                                          # noqa: E731
    z = P.ZONE(b)
    z.SetIsRuleArea(True)
    z.SetDoNotAllowTracks(True)
    z.SetDoNotAllowVias(True)
    z.SetLayerSet(P.LSET.AllCuMask(2))
    frame = P.SHAPE_POLY_SET()
    for hole, d in ((False, 0.2), (True, 2.0)):
        (frame.NewHole if hole else frame.NewOutline)()
        for x, y in ((100 + d, 100 + d), (150 - d, 100 + d), (150 - d, 140 - d), (100 + d, 140 - d)):
            frame.Append(pt(x, y).x, pt(x, y).y, 0, 0 if hole else -1)
    z.SetOutline(frame)
    z.thisown = False
    b.Add(z)
    c = P.PCB_SHAPE(b)
    c.SetShape(P.SHAPE_T_CIRCLE)
    c.SetLayer(P.F_Mask)
    c.SetCenter(pt(125, 120))
    c.SetEnd(pt(135, 120))
    c.SetWidth(P.FromMM(0.3))
    b.Add(c)
    P.SaveBoard(board, b)
    brd = Board(boardfile.extract(_pr(board)))
    shut = [s for s in brd.shapes if s.cls in ("kt", "kv")]
    assert shut and min(s.dist_pt(125, 118) for s in shut) > 5
    assert any(s.dist_pt(125, 101) < 0 for s in shut)
    r = route_board(board, plan={"global": {"time_budget_s": 10}})
    assert r["failed"] == [] and run_drc(board)["unconnected"] == 0


def test_what_is_shut_in_for_good_is_not_searched_again_each_round(crowded, monkeypatch):
    """A pad inside a wall that no track may cross: on a board with 62 such connections each round of the planning looked over the whole board for
    each of them, and so most of its time went to those it could never lay."""
    for ref, x in (("R9", 105), ("C9", 145)):
        B.place_footprint(crowded, "Resistor_SMD:R_0402_1005Metric", ref, "1k", x, 125)
    R.assign_net(crowded, "SHUT", ["R9.1", "C9.1"])
    for box in ((102, 122, 108, 123), (102, 127, 108, 128), (102, 122, 103, 128), (107, 122, 108, 128)):
        pcb_extra.add_keepout(crowded, [[box[0], box[1]], [box[2], box[1]], [box[2], box[3]], [box[0], box[3]]], layers=["F.Cu", "B.Cu"])
    asked, real = [], together.rp.route
    monkeypatch.setattr(together.rp, "route", lambda ctx, conn, *a, **k: asked.append((conn.net, k.get("lateral"))) or real(ctx, conn, *a, **k))

    def do(ctx):
        rounds = [n for _left, n, *_ in together.run(ctx, Budget(2_000_000)).data["tries"]]
        return rounds, _open(ctx)
    rounds, left = _at(crowded, monkeypatch, "together", do)
    wide = [far for net, far in asked if net == "SHUT"]
    assert left >= 1 and len(wide) < sum(rounds), (rounds, left, len(wide))       # (136 in 79 rounds before)


def test_a_supply_pad_far_from_its_pour_finds_its_way_among_the_tracks(crowded):
    """Its way is a track like any other, and it came after all others: when 745 connections had been planned together, 40 pads of four supplies
    found the chip's surroundings full."""
    for ref, x, y in (("R8", 111, 108), ("R9", 138, 108)):
        B.place_footprint(crowded, "Resistor_SMD:R_0402_1005Metric", ref, "1k", x, y, rotation_deg=90)
    for k, ref in enumerate(("C8", "C9")):
        B.place_footprint(crowded, "Resistor_SMD:R_0402_1005Metric", ref, "1k", 120 + 4 * k, 136)
    R.assign_net(crowded, "+5V", ["R8.1", "R9.1", "C8.1", "C9.1"])
    R.add_zone(crowded, "+5V", layer="F.Cu", polygon_mm=[[118, 134.5], [126, 134.5], [126, 137.5], [118, 137.5]])
    out = route_board(crowded, plan=PLAN)
    assert not out["failed"] and not run_drc(crowded)["unconnected"], out["failed"]


def test_the_tries_before_a_plane_is_crossed_leave_time_to_cross_it(crowded, monkeypatch):
    """On a board of 745 connections they took all of the half hour and left 53 open. 16 of those went across its supply plane within a second, once
    that was tried."""
    from kicad_mcp.pcb import guided_route
    left = {}
    for step in ("_give_way", "_across_planes"):
        monkeypatch.setattr(guided_route, step, lambda *a, step=step, **k: left.setdefault(step, Budget.stop_at - time.monotonic()) and {"unrouted_after": 1})
    monkeypatch.setattr(guided_route, "_kept_whole", lambda b, plan: plan)
    monkeypatch.setattr(guided_route, "_plane_layers", lambda b: {"In1.Cu": True, "In2.Cu": False})
    start = Path(crowded).read_bytes()
    route_board(crowded, plan=PLAN, time_limit_s=10_000)
    assert 4_000 < left["_give_way"] <= 5_000 < 9_000 < left["_across_planes"]
    left.clear()                                            # ground's alone: nothing goes on over it in rounds, one run is enough
    Path(crowded).write_bytes(start)
    monkeypatch.setattr(guided_route, "_plane_layers", lambda b: {"In1.Cu": True})
    route_board(crowded, plan=PLAN, time_limit_s=10_000)
    assert left["_give_way"] > 9_000


def test_time_that_crossing_a_plane_left_over_goes_to_more_rounds(crowded, monkeypatch):
    """A board of 450 connections with planes of ground only was cut short at four open, came back with six minutes of its half hour unused, and had
    been finished by three more rounds the time before."""
    from kicad_mcp.pcb import guided_route
    steps = []

    def step(name, *a, **k):
        steps.append(name)
        return {"unrouted_after": 1, "gave_way": [{"open_before": len(steps)}], **({"cut_short": True} if steps == ["tries"] else {})}     # its share is over
    monkeypatch.setattr(guided_route, "_give_way", lambda *a, **k: step("tries"))
    monkeypatch.setattr(guided_route, "_across_planes", lambda *a, **k: {"unrouted_after": 1} if steps.append("planes") is None else {})
    monkeypatch.setattr(guided_route, "_back_from_planes", lambda *a, **k: False)
    monkeypatch.setattr(guided_route, "_kept_whole", lambda b, plan: plan)
    got = route_board(crowded, plan=PLAN, time_limit_s=10_000)
    assert steps == ["tries", "planes", "tries"]
    assert [r["open_before"] for r in got["gave_way"]] == [1, 3]


def test_no_round_begins_that_the_clock_would_cut_off(crowded, monkeypatch):
    """One of them went from three open to eighty, was taken back, and had the board of 450 connections come back a minute after its half hour."""
    from kicad_mcp.pcb import guided_route
    asked = []
    monkeypatch.setattr(guided_route, "_movable", lambda *a: asked.append("moved") or [])
    monkeypatch.setattr(guided_route, "_spots", lambda *a: asked.append("taken up") or [])
    monkeypatch.setattr(guided_route, "_look", lambda *a, **k: ([{"nets": ["A"]}], 0))
    out = {"unrouted_after": 1, "total": 9}
    monkeypatch.setattr(guided_route, "_LASTED", {"moved": 100.0, "taken up": 300.0})
    monkeypatch.setattr(Budget, "stop_at", time.monotonic() + 200)
    assert guided_route._give_way(str(crowded), set(), PLAN, None, out) == {"cut_short": True} and "taken up" not in asked
    monkeypatch.setattr(Budget, "stop_at", time.monotonic() + 50)
    asked.clear()
    assert guided_route._give_way(str(crowded), set(), PLAN, None, out) == {"cut_short": True} and asked == ["moved"]


def test_what_is_kept_back_to_clean_up_grows_with_the_board(crowded, monkeypatch):
    """KiCad's check took a second when the board was bare and sixteen when it was full, and the cleaning up takes as many checks either way: with what
    was kept back for it measured at the start, a run of half an hour came back up to five minutes late."""
    from kicad_mcp._copper.pcb import board as boardmod
    from kicad_mcp.pcb import guided_route
    now = time.monotonic()
    monkeypatch.setattr(guided_route, "_CLOCK", [now + 5_000, now + 10_000])
    monkeypatch.setattr(Budget, "stop_at", now + 10_000)
    guided_route._look(crowded, None, {})
    first = Budget.stop_at
    assert boardmod.LAST_CHECK_S[0] > 0 and first == now + 10_000 - guided_route.FINISH * boardmod.LAST_CHECK_S[0]
    for took, stop in ((100, 8_400), (1, 8_400), (1_000, 5_000)):           # it only ever comes nearer, and half of the time is the search's
        monkeypatch.setattr(boardmod, "LAST_CHECK_S", [took])
        guided_route._look(crowded, None, {})
        assert Budget.stop_at == now + stop
