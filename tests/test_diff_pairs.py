"""A differential pair defined with define_diff_pair is checked against what was routed:
check_diff_pairs reports the skew and edge gap the copper actually has, flags exactly the limits
it breaks, and KiCad's own DRC (kicad-cli) reads the same rule and agrees on skew.

Why: a pair rule KiCad can't parse is silently ignored, a pair whose names KiCad doesn't match
(X_A / X_B) never gets diff-pair treatment, and a checker that measures centre-to-centre instead
of edge-to-edge gap or misses one half's extra length passes a pair that fails at the fab or on
the scope.
"""
from __future__ import annotations

import json
from pathlib import Path

from quality import properties as P

from kicad_mcp.pcb import board as B, diff_pairs as DP, routing as R
from kicad_mcp.pcb.guided_route import route_board

ALLOWED = (ValueError, KeyError, TypeError, FileNotFoundError)
PAIRS = [("USB_D+", "USB_D-"), ("LVDS_P", "LVDS_N"), ("CLK_P0", "CLK_N0"), ("/eth/TX+", "/eth/TX-")]


def _gen_pair(rng):
    """Straight parallel halves: width, edge gap, length, the N half's extra length (skew), and a
    max skew either side of it (the boundary case included)."""
    p, n = rng.choice(PAIRS)
    if rng.random() < 0.3:
        p, n = n, p  # given the wrong way round: must still be one pair
    w = rng.choice([0.15, 0.2, 0.254])
    g = rng.choice([0.1, 0.15, 0.2, 0.3])
    skew = rng.choice([0.0, 0.5, 1.0, 2.5])
    return {"p": p, "n": n, "w": w, "g": g, "L": rng.choice([5.0, 10.0, 17.5]), "skew": skew,
            "max_skew": rng.choice([0.25, 1.0, 3.0, skew])}


def _route(brd, case, gap=None):
    """P half from (110,115) to the right; N half one width+gap below, `skew` mm longer."""
    from kicad_mcp.pcb import routing as R
    w, g, L = case["w"], case["g"] if gap is None else gap, case["L"]
    y = 115.0
    pos = case["p"] if case["p"].rstrip("0123456789_")[-1] in "+P" else case["n"]
    neg = case["n"] if pos == case["p"] else case["p"]
    R.add_track(brd, [[110, y], [110 + L, y]], width_mm=w, net=pos)
    R.add_track(brd, [[110, y + w + g], [110 + L + case["skew"], y + w + g]], width_mm=w, net=neg)


def test_check_reports_measured_skew_and_gap(board):
    """Fails if skew or edge gap is mis-measured, or ok disagrees with skew <= max_skew."""
    def f(case):
        from kicad_mcp import app
        Path(board).with_suffix(".kicad_dru").unlink(missing_ok=True)
        b = app.load(board)
        for t in list(b.GetTracks()):
            b.Remove(t)
        app.save(b, board)
        _route(board, case)
        DP.define_diff_pair(board, case["p"], case["n"], case["w"], case["g"], max_skew_mm=case["max_skew"])
        return DP.check_diff_pairs(board)

    def holds(case, out):
        assert out["checked"] == 1, out
        r = out["pairs"][0]
        assert abs(r["skew_mm"] - case["skew"]) < 1e-3, f"skew {r['skew_mm']}, routed {case['skew']}"
        assert r["gap_seen_mm"] is not None and abs(r["gap_seen_mm"] - case["g"]) < 2e-3, \
            f"gap {r['gap_seen_mm']}, routed edge gap {case['g']}"
        assert r["ok"] == (case["skew"] <= case["max_skew"]), r
        if not r["ok"]:
            assert any(p.startswith("skew") for p in r["problems"]), r["problems"]

    P.postcondition(f, _gen_pair, holds, seeds=range(14))


def test_check_catches_a_widened_gap_and_a_wrong_width(board):
    """The check must fail once the N half is moved off the pair's gap, naming the gap; and once a
    half is drawn at another width, naming the width."""
    case = {"p": "USB_D+", "n": "USB_D-", "w": 0.2, "g": 0.15, "L": 10.0, "skew": 0.0, "max_skew": 1.0}

    def build(rng):
        from kicad_mcp import app
        b = app.load(board)
        for t in list(b.GetTracks()):
            b.Remove(t)
        app.save(b, board)
        _route(board, case)
        DP.define_diff_pair(board, "USB_D+", "USB_D-", 0.2, 0.15, max_skew_mm=1.0)
        return board

    def check(brd):
        r = DP.check_diff_pairs(brd)
        assert r["ok"], "; ".join(p for row in r["pairs"] for p in row["problems"])

    def widen(brd):
        from kicad_mcp import app
        b = app.load(brd)
        for t in list(b.GetTracks()):
            if t.GetNetname() == "USB_D-":
                b.Remove(t)
        app.save(b, brd)
        _route_half(brd, "USB_D-", 0.2, 115 + 0.2 + 0.4)

    def thin(brd):
        from kicad_mcp.pcb import routing as R
        R.add_track(brd, [[120, 115], [125, 115]], width_mm=0.1, net="USB_D+")

    P.catches(check, build, break_it=widen, named=lambda _: ["gap"], seeds=range(1))
    P.catches(check, build, break_it=thin, named=lambda _: ["width"], seeds=range(1))


def _route_half(brd, net, w, y):
    from kicad_mcp.pcb import routing as R
    R.add_track(brd, [[110, y], [120, y]], width_mm=w, net=net)


def test_define_is_idempotent_and_writes_the_net_class(board):
    """Defining the same pair twice leaves one rule; the net class carries the pair's width/gap and
    holds both nets."""
    from kicad_mcp.pcb import rules
    case = {"p": "LVDS_P", "n": "LVDS_N", "w": 0.2, "g": 0.15, "L": 8.0, "skew": 0.0, "max_skew": 1.0}
    _route(board, case)

    def act(brd):
        DP.define_diff_pair(brd, "LVDS_P", "LVDS_N", 0.2, 0.15, max_skew_mm=1.0)

    P.idempotent_in_place(act, lambda rng: board,
                          observe=lambda b: Path(b).with_suffix(".kicad_dru").read_text(encoding="utf-8"),
                          seeds=range(2))
    assert len(DP.list_diff_pairs(board)) == 1
    cls = rules.list_net_classes(board)
    dp = next(v for k, v in (cls.get("classes", cls) or {}).items() if k == "DP_LVDS") \
        if isinstance(cls.get("classes", cls), dict) else next(c for c in cls["classes"] if c["name"] == "DP_LVDS")
    assert abs(dp["diff_pair_gap_mm"] - 0.15) < 1e-6 and abs(dp["diff_pair_width_mm"] - 0.2) < 1e-6, dp


def test_kicad_drc_agrees_on_skew(board):
    """kicad-cli DRC reads the generated rule: a pair over its max skew gets a skew violation, the
    same pair within it gets none. (A rule KiCad can't parse would give neither.)"""
    from kicad_mcp import app
    from kicad_mcp.checks.cli_tools import run_drc

    def skew_violations(skew, max_skew):
        b = app.load(board)
        for t in list(b.GetTracks()):
            b.Remove(t)
        app.save(b, board)
        _route(board, {"p": "USB_D+", "n": "USB_D-", "w": 0.2, "g": 0.15, "L": 10.0, "skew": skew})
        DP.define_diff_pair(board, "USB_D+", "USB_D-", 0.2, 0.15, max_skew_mm=max_skew)
        rep = json.loads(Path(run_drc(board, max_items=0)["report"]).read_text(encoding="utf-8"))
        return [v for v in rep["violations"] if "skew" in v["type"]], rep

    bad, rep = skew_violations(2.0, 0.5)
    assert bad, f"KiCad reported no skew violation for 2 mm skew > 0.5 mm: {[v['type'] for v in rep['violations']]}"
    good, _ = skew_violations(0.2, 0.5)
    assert not good, good


def test_non_pairs_and_hostile_input_are_refused(board):
    from kicad_mcp.pcb import routing as R
    R.add_track(board, [[110, 115], [115, 115]], width_mm=0.2, net="SIG_A")
    R.add_track(board, [[110, 116], [115, 116]], width_mm=0.2, net="SIG_B")
    try:
        DP.define_diff_pair(board, "SIG_A", "SIG_B", 0.2, 0.15)
        raise AssertionError("SIG_A/SIG_B accepted as a pair; KiCad would not treat them as one")
    except ValueError:
        pass
    bad = [None, "", "X+", "Y'+", float("nan"), -1, 0, 1e9, [], "a" * 300, True]

    def gen(rng):
        return [rng.choice(bad + ["USB_D+"]), rng.choice(bad + ["USB_D-"]), rng.choice(bad + [0.2]),
                rng.choice(bad + [0.15]), rng.choice(bad + [None, 1.0])]

    P.never_crashes(lambda a: DP.define_diff_pair(board, a[0], a[1], a[2], a[3], max_skew_mm=a[4]),
                    gen, allowed=ALLOWED, seeds=range(60))
    P.never_crashes(lambda a: DP.check_diff_pairs(board, pairs=a[0] if isinstance(a[0], list) else [a[0]]),
                    gen, allowed=ALLOWED, seeds=range(20))


def test_the_widest_pair_does_not_set_the_width_of_the_whole_board(tmp_path):
    """Mistake caught: the width of one pair read as every net's minimum. Signals were laid as wide as the widest pair,
    and a board with two pairs of different widths was refused ("width=0.14 is below the board's minimum 0.17")."""
    from kicad_mcp._copper.pcb.guided.model import dru_minimums
    dru = tmp_path / "x.kicad_dru"
    rule = lambda name, cond, con: f'(rule "{name}"\n\t(condition "{cond}")\n\t(constraint track_width {con}))\n'  # noqa: E731
    pair = rule("diffpair_USB", "A.NetName == '/USB_D+' || A.NetName == '/USB_D-'", "(min 0.17mm) (opt 0.17mm)")
    dru.write_text("(version 1)\n" + pair + rule("all", "A.Type == 'track'", "(min 0.12mm)"), encoding="utf-8")
    assert dru_minimums(dru) == {"track_width": 0.12}
    # a rule that gives no width to lay, or whose condition is not only names, still holds everywhere
    for cond, con in (("A.NetName == '/USB_D+'", "(min 0.17mm)"),
                      ("A.NetName == '/USB_D+' && A.insideArea('x')", "(min 0.17mm) (opt 0.17mm)")):
        dru.write_text("(version 1)\n" + rule("r", cond, con), encoding="utf-8")
        assert dru_minimums(dru) == {"track_width": 0.17}, (cond, con)


def test_a_width_a_rule_asks_for_is_not_tried_thinner(board):
    """Mistake caught: a pair that doesn't fit at its rule's width was routed at the Default width, which KiCad's DRC then
    refused: search time spent on copper that is taken away again, and a reason that hides the real one."""
    from kicad_mcp.pcb import board as B, routing as R
    from kicad_mcp.pcb.guided_route import route_board
    B.place_footprint(board, "Package_QFP:LQFP-48_7x7mm_P0.5mm", "U1", "x", 120, 115)
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 112, 104)
    R.assign_net(board, "USB_D+", ["U1.3", "R1.1"])
    R.assign_net(board, "USB_D-", ["U1.4", "R1.2"])
    for i in (1, 2, 5, 6):
        R.assign_net(board, f"N{i}", [f"U1.{i}"])
    DP.define_diff_pair(board, "USB_D+", "USB_D-", width_mm=0.5, gap_mm=0.2)      # wider than the pads' pitch allows
    out = route_board(board, plan={"global": {"time_budget_s": 10}})
    assert out["failed"] and not any("track_width" in f["reason"] for f in out["failed"]), out["failed"]


def test_the_halves_may_part_towards_a_wide_connector(board):
    """Side by side at 0.15 mm, then 1 mm apart for the last bit to a connector: KiCad's DRC calls that an error unless the pair says
    how far they may part; what is too close stays one. No gap below the usual upper end is taken for a widest one."""
    import pytest
    from kicad_mcp.pcb import routing as R
    from kicad_mcp.checks.cli_tools import run_drc
    R.add_track(board, [[110, 115], [120, 115], [120.5, 114.5], [123, 114.5]], width_mm=0.2, net="USB_D+")
    R.add_track(board, [[110, 115.35], [120, 115.35], [120.5, 115.7], [123, 115.7]], width_mm=0.2, net="USB_D-")

    def wrong():
        rep = json.loads(Path(run_drc(board, max_items=0)["report"]).read_text(encoding="utf-8"))
        return [v for v in rep["violations"] if v["type"] == "diff_pair_gap_out_of_range"]

    DP.define_diff_pair(board, "USB_D+", "USB_D-", 0.2, 0.15)
    assert wrong()
    DP.define_diff_pair(board, "USB_D+", "USB_D-", 0.2, 0.15, gap_max_mm=1.2)
    assert not wrong() and DP.check_diff_pairs(board)["ok"]
    DP.define_diff_pair(board, "USB_D+", "USB_D-", 0.2, 0.3, gap_max_mm=1.2)
    assert wrong()
    with pytest.raises(ValueError):
        DP.define_diff_pair(board, "USB_D+", "USB_D-", 0.2, 0.15, gap_max_mm=0.1)


def test_a_pair_whose_pins_cross_keeps_its_skew_limit(board):
    """No room for the pair as two lanes, because its pins are swapped at one end: its halves are laid one by one. The second went round the first,
    5.7 mm longer, over the limit of 4; now it is laid again beside its partner, under it where that is what the limit takes."""
    for ref, x, y in (("R1", 110, 115), ("R2", 110, 119), ("R3", 122, 115), ("R4", 122, 119)):
        B.place_footprint(board, "Resistor_SMD:R_0402_1005Metric", ref, "1k", x, y)
    R.assign_net(board, "USB_D+", ["R1.2", "R4.1"])
    R.assign_net(board, "USB_D-", ["R2.2", "R3.1"])
    DP.define_diff_pair(board, "USB_D+", "USB_D-", 0.2, 0.15, max_skew_mm=4.0)
    dru = Path(board).with_suffix(".kicad_dru")
    dru.write_text(dru.read_text().replace("(max 0.17mm)", "(max 5mm)"))        # (its pins are further apart than its lanes)
    r = route_board(board, plan={"global": {"time_budget_s": 20}})
    pair, = DP.check_diff_pairs(board)["pairs"]
    assert not r["failed"] and pair["skew_mm"] <= 4.0 and not r["drc"]["errors"], (pair, r["drc"]["top"])
