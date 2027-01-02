"""set_net_class(patterns=[...]) puts exactly the nets the wildcard matches into the class, as KiCad
itself resolves it after reloading the board and project, and nets=[...] puts exactly those;
delete_net_class takes them all out again, for good (a later class of the same name starts empty).

Why: a pattern saved in a form KiCad doesn't match (or matched as a regex where a wildcard was
meant, or the reverse) leaves power nets on Default widths with no error anywhere.
"""
from __future__ import annotations

import zlib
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
        name = f"C{zlib.crc32(case['pattern'].encode()) % 1000}"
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


def test_deleting_one_class_leaves_the_others(board):
    """Fails if taking one class away also takes the nets and patterns off the others, which then fall back to Default
    widths with no word said."""
    from kicad_mcp import app
    from kicad_mcp.pcb import routing as R, rules
    for i, n in enumerate(NETS):
        R.add_track(board, [[110 + 2 * i, 110], [110 + 2 * i, 112]], width_mm=0.25, net=n)

    def gen(rng):
        nets = rng.sample(NETS, rng.randint(3, len(NETS)))
        cut = sorted(rng.sample(range(1, len(nets)), 2))
        sets = [nets[:cut[0]], nets[cut[0]:cut[1]], nets[cut[1]:]]
        return {"classes": {f"K{i}": (s, rng.random() < 0.5) for i, s in enumerate(sets)}, "gone": f"K{rng.randrange(3)}"}

    def f(c):
        for name, (nets, as_patterns) in c["classes"].items():
            rules.set_net_class(board, name, track_width_mm=0.5, **{"patterns" if as_patterns else "nets": nets})
        rules.delete_net_class(board, c["gone"])
        app.forget(board)
        b = pcbnew.LoadBoard(board)
        b.SynchronizeNetsAndNetClasses(False)
        got = {name: {str(k) for k, v in b.GetNetsByName().items() if name in str(v.GetNetClassName()).split(",")}
               for name in c["classes"]}
        for name in c["classes"]:
            if name != c["gone"]:
                rules.delete_net_class(board, name)
        return got

    P.matches_reference(f, lambda c: {k: set() if k == c["gone"] else set(nets) for k, (nets, _) in c["classes"].items()},
                        gen, seeds=range(8))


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


def test_a_net_takes_the_values_of_the_class_it_was_last_named_in(board):
    """Catches: a net named in a second class left in the first as well, so KiCad takes the width of the one that comes
    first in the alphabet and list_net_classes shows the net in neither."""
    from kicad_mcp import app
    from kicad_mcp.pcb import routing as R, rules
    for i, n in enumerate(NETS):
        R.add_track(board, [[110 + 2 * i, 110], [110 + 2 * i, 112]], width_mm=0.25, net=n)
    default = {c["name"]: c for c in rules.list_net_classes(board)["classes"]}["Default"]["track_width_mm"]

    def gen(rng):
        return [(rng.choice(["Aa", "Mid", "Zz"]), rng.choice([0.3, 0.45, 0.8]), rng.sample(NETS, rng.randint(1, 3)))
                for _ in range(rng.randint(2, 4))]

    def f(calls):
        for c in {c["name"] for c in rules.list_net_classes(board)["classes"]} - {"Default"}:
            rules.delete_net_class(board, c)
        for name, width, nets in calls:
            assert "other_class_first" not in rules.set_net_class(board, name, track_width_mm=width, nets=nets)
        listed = {n: c["name"] for c in rules.list_net_classes(board)["classes"] for n in c["nets"]}
        app.forget(board)
        b = pcbnew.LoadBoard(board)     # what KiCad itself takes from the saved files
        return listed, {n: round(rules.net_class_widths(b, n)["track"] / 1e6, 4) for n in NETS}

    def holds(calls, out):
        of, width = {n: "Default" for n in NETS}, {"Default": default}
        for name, w, nets in calls:
            width[name] = w
            of.update(dict.fromkeys(nets, name))
        assert out == (of, {n: width[c] for n, c in of.items()})

    P.postcondition(f, gen, holds, seeds=range(12))


def test_a_class_that_a_wildcard_overrules_says_so(board):
    """Catches: set_net_class answering as if its width held for a net that a wildcard also puts in a class KiCad
    ranks first, or a net in two classes listed in none."""
    from kicad_mcp.pcb import routing as R, rules
    R.add_track(board, [[110, 110], [110, 112]], width_mm=0.25, net="GND")
    rules.set_net_class(board, "All", track_width_mm=0.5, patterns=["*"])
    out = rules.set_net_class(board, "Sig", track_width_mm=0.3, nets=["GND"])
    assert out["other_class_first"] == ["GND: track_width_mm from class All, which this net is in too"], out
    by = {c["name"]: c["nets"] for c in rules.list_net_classes(board)["classes"]}
    assert "GND" in by["All"] and "GND" in by["Sig"], by
    assert "other_class_first" not in rules.set_net_class(board, "Aa", track_width_mm=0.3, nets=["GND"])


def test_a_pattern_that_matches_no_net_is_named(board):
    """Catches: patterns=['PWR_*'] where the nets are /PWR_A and /PWR_B saved without a word, every track at the Default width. What matches is asked of KiCad,
    which reads wildcards and regular expressions; the class it makes for that, and the patterns of others, must not stay or go."""
    from kicad_mcp.pcb import routing as R, rules
    for i, n in enumerate(("/PWR_A", "/PWR_B", "GND")):
        R.add_track(board, [[110 + 2 * i, 110], [110 + 2 * i, 112]], width_mm=0.25, net=n)
    rules.set_net_class(board, "GROUND", track_width_mm=0.5, patterns=["G*"])
    r = rules.set_net_class(board, "PWR", track_width_mm=0.8, patterns=["/PWR_*", "PWR_*", "/PWR_[AB]", "/pwr_a"])
    assert [x.split(":")[0] for x in r["patterns_without_net"]] == ["PWR_*", "/pwr_a"] and "/PWR_A" in r["patterns_without_net"][0], r
    assert "patterns_without_net" not in rules.set_net_class(board, "PWR", patterns=["*PWR*"])
    got = rules.list_net_classes(board)
    assert {c["name"]: c["nets"] for c in got["classes"]} == {"Default": [], "GROUND": ["GND"], "PWR": ["/PWR_A", "/PWR_B"]} or \
        {c["name"]: c["nets"] for c in got["classes"] if c["name"] != "Default"} == {"GROUND": ["GND"], "PWR": ["/PWR_A", "/PWR_B"]}, got
    assert {p["pattern"] for p in got["patterns"]} == {"G*", "/PWR_*", "PWR_*", "/PWR_[AB]", "/pwr_a", "*PWR*"}, got


def test_the_preset_says_what_it_does_not_cover(board):
    """JLCPCB wants 0.28 mm from a part's hole to a track, and KiCad's one setting for holes is the 0.2 that vias need. Catches: a board that passes its DRC by the
    preset and is then refused by fab_package, with nothing said of it before."""
    from kicad_mcp.pcb import rules
    got = rules.set_design_rules(board, preset="jlcpcb")
    limits, _ = rules.fab_limits(board, "jlcpcb")
    assert got["besides_these"] == {k: v for k, v in limits.items() if not k.startswith("min_")} and got["besides_these"]["part_hole_to_track_mm"] == 0.28, got
    assert "besides_these" not in rules.set_design_rules(board, min_clearance_mm=0.2)
