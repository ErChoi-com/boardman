"""set_net_class(patterns=[...]) puts exactly the nets the wildcard matches into the class, as KiCad
itself resolves it after reloading the board and project, and nets=[...] puts exactly those;
delete_net_class takes them all out again, for good (a later class of the same name starts empty).

Why: a pattern saved in a form KiCad doesn't match (or matched as a regex where a wildcard was
meant, or the reverse) leaves power nets on Default widths with no error anywhere.
"""
from __future__ import annotations

import fnmatch

import pcbnew
from quality import properties as P

NETS = ["PWR_3V3", "PWR_5V", "PWR_IN", "SIG_A", "SIG_B", "GND", "PWRX", "XPWR_1", "/sub/PWR_9"]


def _gen(rng):
    """A wildcard pattern and/or an explicit net list; overlaps and near-misses (PWRX, XPWR_1)."""
    pat = rng.choice(["PWR_*", "SIG_?", "*PWR*", "GND", "/sub/*"])
    nets = rng.sample(NETS, rng.randint(0, 2))
    return {"pattern": pat, "nets": nets}


def test_pattern_and_net_assignment_match_kicad(board):
    from kicad_mcp import app
    from kicad_mcp.pcb import routing as R, rules
    x = 110
    for n in NETS:
        R.add_track(board, [[x, 110], [x, 112]], width_mm=0.25, net=n)
        x += 2

    def f(case):
        name = f"C{abs(hash(case['pattern'])) % 1000}"
        rules.set_net_class(board, name, track_width_mm=0.5, patterns=[case["pattern"]], nets=case["nets"])
        app.forget(board)
        b = pcbnew.LoadBoard(board)  # what KiCad resolves from the saved .kicad_pro
        b.SynchronizeNetsAndNetClasses(False)
        got = {str(k) for k, v in b.GetNetsByName().items() if str(k) and name in str(v.GetNetClassName()).split(",")}
        rules.delete_net_class(board, name)
        app.forget(board)
        b = pcbnew.LoadBoard(board)
        b.SynchronizeNetsAndNetClasses(False)
        left = {str(k) for k, v in b.GetNetsByName().items() if name in str(v.GetNetClassName()).split(",")}
        assert not left, f"delete_net_class({name}) left {sorted(left)} in the class"
        return name, got

    def holds(case, out):
        name, got = out
        want = {n for n in NETS if fnmatch.fnmatchcase(n, case["pattern"])} | set(case["nets"])
        assert got == want, f"class {name} ({case}): KiCad put {sorted(got)} in it, expected {sorted(want)}"

    P.postcondition(f, _gen, holds, seeds=range(12))


def test_a_net_the_board_does_not_have_is_named(board):
    """Catches: a class or length rule given 'VCC' where the net is '/VCC' saved without a word, so the tracks keep the
    Default width and the lengths go unchecked."""
    from kicad_mcp.pcb import highspeed as H, routing as R, rules
    for i, n in enumerate(("/VCC", "GND")):
        R.add_track(board, [[110 + 2 * i, 110], [110 + 2 * i, 112]], width_mm=0.25, net=n)
    for r in (rules.set_net_class(board, "PWR", track_width_mm=0.8, nets=["VCC", "GND", "typo"]),
              H.add_length_rule(board, "L", ["VCC", "GND", "typo"], max_mm=50)):
        said = r.get("not_on_board", [])
        assert len(said) == 2 and said[0].startswith("VCC:") and "/VCC" in said[0] and said[1].startswith("typo:"), r
    for r in (rules.set_net_class(board, "PWR", nets=["/VCC", "GND"]), H.add_length_rule(board, "M", ["/VCC", "GND"], max_mm=50)):
        assert "not_on_board" not in r, r
    r = H.add_length_rule(board, "N", ["/V*", "G?D", "DQ*"], max_mm=1)       # a pattern is no missing net, and KiCad reads it
    assert r["not_on_board"] == ["DQ*: no net of the board has such a name"], r
    from kicad_mcp.checks.cli_tools import run_drc
    long = [v for v in run_drc(board)["details"] if v["type"] == "length_out_of_range"]
    assert {i[i.index("[") + 1:i.index("]")] for v in long for i in v["items"]} == {"/VCC", "GND"}, long
