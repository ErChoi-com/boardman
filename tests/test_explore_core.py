"""The candidate-search engine scores, ranks and writes exactly as its rules say: the constraints layer in
the documented order (defaults, intent.json, boardman_constraints.json, the call's argument) and refuse
anything they don't know; a hard term over its limit rejects a candidate, and one that makes a hard term
worse than the design as it is can never be written; the penalty is the weighted sum and grows with every
count; a candidate is written only when it makes no hard term worse and beats the design, after a checkpoint; workers run in their own process and their
failures come back as errors, not crashes.

Why: a constraints typo that silently does nothing, a hard limit that never fires (or fires on what the
design already had), or a candidate written over a better design are the mistakes that would make the
search look like it works while it doesn't.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import zlib
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401  (registers every tool, both sides' terms)
from kicad_mcp.explore import explore_core as E

SIDES = ("pcb", "schematic")


def _terms(side):
    return sorted(E.REGISTRY[side].terms)


def _gen_counts(rng):
    """Random counts for a random subset of a side's terms (ints and floats, zeros included), plus base
    counts for some of them."""
    side = rng.choice(SIDES)
    ts = _terms(side)
    counts = {t: rng.choice([0, 0, 1, 2, 7, round(rng.uniform(0, 50), 2)]) for t in rng.sample(ts, rng.randint(1, len(ts)))}
    base = {t: rng.choice([0, 1, 5]) for t in counts if rng.random() < 0.4}
    return {"side": side, "counts": counts, "base": base}


def test_score_is_weighted_sum_and_hard_limits_follow_base():
    """Mistake caught: a hard term compared to its limit with >= instead of >, the base ignored (rejecting
    what the design already had) or the base applied to soft terms, a hard term let through because its
    weight is 0, or a penalty that isn't weight x count."""
    def f(c):
        return E.score(c["counts"], E.load(None, c["side"]), c["base"])

    def holds(c, s):
        cons = E.load(None, c["side"])
        want = sum(cons["weights"][t] * float(v) for t, v in c["counts"].items())
        assert abs(s["total"] - want) < 1e-3, (s["total"], want)
        hard = [t for t, v in c["counts"].items() if t in cons["hard"] and v is not None]
        fails = sorted(t for t in hard if c["counts"][t] > cons["params"].get(f"{t}_max", 0))
        worse = sorted(t for t in fails if c["counts"][t] > c["base"].get(t, 0))
        assert s["hard_failures"] == fails, (s["hard_failures"], fails)
        assert s["worse_than_current"] == worse, (s["worse_than_current"], worse)
        assert s["rejected"] == bool(fails)
        assert set(s["terms"]) == set(c["counts"])
    P.postcondition(f, _gen_counts, holds, seeds=range(200))
    # worked by hand, default weights: 3 vias x 1 + 10 mm x 0.05 + 2 DRC errors x 100
    pcb = E.load(None, "pcb")
    s = E.score({"vias": 3, "length": 10.0, "drc_errors": 2}, pcb, {"drc_errors": 2})
    assert (s["total"], s["hard_failures"], s["worse_than_current"]) == (203.5, ["drc_errors"], [])
    s = E.score({"drc_errors": 3}, pcb, {"drc_errors": 2})
    assert s["worse_than_current"] == ["drc_errors"] and s["rejected"]
    s = E.score({"vias": 3, "netlist_changed": 5, "drc_errors": None}, pcb)   # another side's term, a term not run
    assert (s["total"], set(s["terms"]), s["rejected"]) == (3.0, {"vias"}, False), s
    free = E.load(None, "pcb", {"weights": {"keepout_copper": 0}})       # weight 0: no penalty, still a limit
    s = E.score({"keepout_copper": 9}, free, {})
    assert (s["total"], s["hard_failures"]) == (0.0, ["keepout_copper"]), s
    soft = E.load(None, "pcb", {"soft": ["keepout_copper"]})              # "soft" is what drops the limit
    assert E.score({"keepout_copper": 9}, soft, {})["hard_failures"] == []
    lim = E.load(None, "pcb", {"params": {"keepout_copper_max": 2}})
    assert E.score({"keepout_copper": 2}, lim, {})["hard_failures"] == []
    assert E.score({"keepout_copper": 3}, lim, {})["hard_failures"] == ["keepout_copper"]


def test_fixed_limits_cant_be_switched_off():
    """Mistake caught: a fixed rule (DRC, fab minimums, unrouted, overlapping or off-board parts, the
    schematic's netlist) turned off by a weight of 0, by listing it as soft or by raising its limit, so the
    search writes a board the fab rejects."""
    fixed = {side: sorted(t for t, d in E.REGISTRY[side].terms.items() if d.fixed) for side in SIDES}
    assert {"drc_errors", "fab_minimums", "unrouted", "courtyard_overlap", "off_board"} <= set(fixed["pcb"])
    assert "netlist_changed" in fixed["schematic"]
    for side, ts in fixed.items():
        for t in ts:
            assert t in E.load(None, side)["hard"]
            for bad in ({"weights": {t: 0}}, {"soft": [t]}, {"params": {f"{t}_max": 1}}):
                try:
                    E.load(None, side, bad)
                except ValueError:
                    continue
                raise AssertionError(f"{side} {bad} was accepted")
            assert E.load(None, side, {"weights": {t: 500}})["weights"][t] == 500   # a heavier weight is fine


def test_score_grows_with_any_count():
    """Mistake caught: a term whose penalty goes down as its count goes up (a sign error), or one that is
    dropped from the total."""
    def pairs(rng):
        c = _gen_counts(rng)
        t = rng.choice(sorted(c["counts"]))
        b = dict(c["counts"])
        b[t] = b[t] + rng.choice([1, 3, 0.5])
        return ({"side": c["side"], "counts": c["counts"]}, {"side": c["side"], "counts": b})

    P.monotonic(lambda c: E.score(c["counts"], E.load(None, c["side"]))["total"], pairs, seeds=range(150))


def test_rank_puts_passing_candidates_first():
    """Mistake caught: ranking by penalty alone, so a cheap candidate that breaks a hard limit beats a
    clean one."""
    def gen(rng):
        rows = []
        for i in range(rng.randint(2, 8)):
            h = ["x", "y"][:rng.randint(0, 2)]
            rows.append({"name": f"c{i}", "hard_failures": h, "worse_than_current": h[:rng.randint(0, len(h))],
                         "total": rng.uniform(0, 100)})
        return rows

    def holds(rows, ranked):
        names = [r["name"] for r in ranked]
        writable = [r for r in ranked if not r["worse_than_current"]]
        assert ranked[:len(writable)] == writable, names     # every writable one before any that is not
        for a, b in zip(ranked, ranked[1:]):
            if len(a["worse_than_current"]) == len(b["worse_than_current"]):
                assert len(a["hard_failures"]) <= len(b["hard_failures"]), names
                if len(a["hard_failures"]) == len(b["hard_failures"]):
                    assert a["total"] <= b["total"], names

    P.postcondition(lambda rows: sorted(rows, key=lambda r: E.rank_key(r, r["name"])), gen, holds, seeds=range(80))


def _write(folder: Path, intent=None, file=None):
    if intent is not None:
        (folder / "intent.json").write_text(json.dumps({"layout": intent}), encoding="utf-8")
    if file is not None:
        (folder / E.FILE).write_text(json.dumps(file), encoding="utf-8")
    return str(folder / "x.kicad_pcb")


def test_constraints_layer_in_order(work):
    """Mistake caught: a layer applied in the wrong order (the project file losing to intent.json, or the
    call's argument losing to either), or a layer read but not listed in sources."""
    def gen(rng):
        return {"i": rng.choice([None, 2.0]), "f": rng.choice([None, 3.0]), "a": rng.choice([None, 4.0]),
                "hard": rng.choice([None, "vias"])}

    def f(c):
        d = work / f"p{zlib.crc32(json.dumps(c).encode()):x}"
        d.mkdir(exist_ok=True)
        path = _write(d, {"pcb": {"weights": {"vias": c["i"]}}} if c["i"] else None,
                      {"pcb": {"weights": {"vias": c["f"]}, **({"hard": [c["hard"]]} if c["hard"] else {})}}
                      if c["f"] else None)
        return E.load(path, "pcb", {"weights": {"vias": c["a"]}} if c["a"] else None)

    def holds(c, cons):
        want = c["a"] or c["f"] or c["i"] or E.REGISTRY["pcb"].terms["vias"].weight
        assert cons["weights"]["vias"] == want
        srcs = ["defaults"] + [n for n, k in (("intent.json layout", "i"), (E.FILE, "f"), ("argument", "a")) if c[k]]
        assert cons["sources"] == srcs, cons["sources"]
        assert ("vias" in cons["hard"]) == bool(c["f"] and c["hard"])
        assert cons["params"] == E._defaults("pcb")["params"]
    P.postcondition(f, gen, holds, seeds=range(30))


def test_a_sheet_in_a_sub_folder_gets_the_projects_constraints(work):
    """Mistake caught: constraints read from the file's own folder, so a sheet kept in a sub-folder of the
    project is searched with the defaults instead of the project's own rules."""
    import kicad_mcp.design.project as project
    proj = project.create_project(str(work), "t")
    pd = Path(proj["project"]).parent
    _write(pd, {"schematic": {"weights": {"wire_length": 7.0}}}, {"schematic": {"weights": {"bends": 9.0}}})
    (pd / "sheets").mkdir()
    (pd / "sheets" / "power.kicad_sch").write_text("(kicad_sch)", encoding="utf-8")
    cons = E.load(str(pd / "sheets" / "power.kicad_sch"), "schematic")
    assert (cons["weights"]["wire_length"], cons["weights"]["bends"]) == (7.0, 9.0), cons["weights"]
    assert cons["sources"] == ["defaults", "intent.json layout", E.FILE]


def _gen_bad(rng):
    """A constraints override with exactly one mistake in it."""
    side = rng.choice(SIDES)
    t = rng.choice(_terms(side))
    p = rng.choice(sorted(E.REGISTRY[side].params))
    return {"side": side, "c": rng.choice([
        {"weight": {t: 1}},                         # misspelt key
        {"weights": {t + "x": 1}},                  # unknown term
        {"weights": {t: -1}}, {"weights": {t: "2"}}, {"weights": {t: True}}, {"weights": {t: float("nan")}},
        {"weights": [t]}, {"hard": t}, {"hard": [t + "_"]}, {"soft": [1]}, {"hard": [t], "soft": [t]},
        {"params": {p + "_typo": 1}}, {"params": {t + "_max": -2}},
        {"params": {p: object()}}, {"params": []}, "vias", [], 3,
    ])}


def test_bad_constraints_are_refused():
    """Mistake caught: a typo or wrong type in the constraints accepted and silently ignored (or crashing
    with something other than a ValueError naming it)."""
    def f(c):
        try:
            E.load(None, c["side"], c["c"])
        except ValueError:
            return "refused"
        return "accepted"
    P.postcondition(f, _gen_bad, lambda c, out: out == "refused", seeds=range(150))


def test_bad_constraints_files_are_refused(work):
    """Mistake caught: a constraints file (or intent.json's layout block) with an unknown key, a side that is
    not an object, or that is not JSON, read as if it were empty."""
    for i, (name, text) in enumerate([(E.FILE, '{"layout": {}}'), (E.FILE, "{not json"), (E.FILE, "[1, 2]"),
                                      (E.FILE, '{"pcb": {"weights": {"nope": 1}}}'), (E.FILE, '{"pcb": []}'),
                                      ("intent.json", "{not json"), ("intent.json", '{"layout": []}'),
                                      ("intent.json", '{"layout": {"pcb": {"weights": {"nope": 1}}}}')]):
        d = work / f"b{i}"
        d.mkdir()
        (d / name).write_text(text, encoding="utf-8")
        try:
            E.load(str(d / "x.kicad_pcb"), "pcb")
        except ValueError:
            continue
        raise AssertionError(f"{text!r} was accepted")
    try:
        E.load(None, "board")
    except ValueError:
        pass
    else:
        raise AssertionError("an unknown side was accepted")


def test_typed_params_keep_their_types():
    """Mistake caught: a list or dict parameter accepting a number (and then crashing a measurer), or
    <term>_max accepted for a term that doesn't exist."""
    cons = E.load(None, "pcb", {"params": {"keepouts": [[0, 0, 1, 1]], "vias_max": 3, "fab": "jlcpcb"}})
    assert cons["params"]["vias_max"] == 3 and cons["params"]["keepouts"] == [[0, 0, 1, 1]]
    for bad in ({"keepouts": 3}, {"fab": 1}, {"nonterm_max": 1}, {"groups": []}, {"fab": "nofab"},
                {"keepouts": [[1, 1, 0, 0]]}, {"keepouts": [[0, 0, 1]]}, {"keepouts": [["0", 0, 1, 1]]},
                {"high_speed": [1]}, {"hot": "U1"}, {"groups": {"a": "U1"}}, {"groups": {"a": [2]}},
                {"impedance": {"USB*": 0}}, {"impedance": {"USB*": "90"}}, {"proxy_weights": {"ratsnest_mm": -1}},
                {"proxy_weights": {"nope": 1}}):
        try:
            E.load(None, "pcb", {"params": bad})
        except ValueError:
            continue
        raise AssertionError(f"{bad} was accepted")


def test_matches_globs_and_sheet_paths():
    """Mistake caught: a hierarchical net (/sheet/USB_DP) not matching the pattern its short name matches."""
    assert E.matches("/usb/USB_DP", ["USB_D?"]) and E.matches("U12", ["U1*"]) and E.matches("CLK", ["CLK"])
    assert not E.matches("/usb/USB_DP", ["CLK*"]) and not E.matches("X", []) and not E.matches("X", None)


def test_describe_lists_every_term():
    """Mistake caught: a registered term missing from get_layout_constraints, so the user can't see or set it."""
    for side in SIDES:
        d = E.describe(side, E.load(None, side))
        assert set(d["terms"]) == set(_terms(side))
        assert all(d["terms"][t]["counts"] for t in d["terms"])


def test_measurer_must_name_registered_terms():
    """Mistake caught: a measurer reporting a term nobody registered (its count would never be scored)."""
    try:
        E.measurer("pcb", "place", "no_such_term")(lambda ctx, p: {})
    except ValueError:
        return
    raise AssertionError("accepted a measurer for an unregistered term")


def test_measure_runs_only_the_asked_stages_and_keeps_named_terms():
    """Mistake caught: a stage's measurer run when its stage wasn't asked for (a DRC on an unrouted
    placement), or a measurer's stray keys leaking into the counts."""
    side = E.REGISTRY["pcb"]
    saved = list(side.measurers)
    try:
        side.measurers[:] = [("a", lambda ctx, p: {"vias": 1, "junk": 9}, ("vias",)),
                             ("b", lambda ctx, p: {"length": 2.0}, ("length",))]
        assert E.measure("pcb", None, E.load(None, "pcb"), ("a",)) == {"vias": 1}
        assert E.measure("pcb", None, E.load(None, "pcb"), ("a", "b")) == {"vias": 1, "length": 2.0}
    finally:
        side.measurers[:] = saved


def _row(name, total, hard, f):
    """hard: (failing, worse than now)."""
    fails, worse = hard
    return {"name": name, "score": total, "hard_failures": fails, "worse_than_current": worse,
            "rejected": bool(fails), "terms": {}, "f": str(f)}


CLEAN, FAILS, WORSE = ([], []), (["drc_errors"], []), (["drc_errors"], ["drc_errors"])


def test_choose_writes_only_a_clean_better_candidate(work):
    """Mistake caught: writing a candidate that breaks a hard limit or scores worse than the design as it
    is, writing without a checkpoint, or reporting written when nothing was."""
    import kicad_mcp.design.project as project
    proj = project.create_project(str(work), "t")
    target = Path(proj["schematic"])
    original = target.read_text(encoding="utf-8")
    cand = work / "cand.kicad_sch"
    cand.write_text(original.replace("(paper", "(paper ", 1), encoding="utf-8")

    def gen(rng):
        return {"cur": rng.choice([5.0, 50.0]), "rows": [(f"r{i}", rng.choice([1.0, 20.0, 80.0]),
                                                           rng.choice([CLEAN, CLEAN, FAILS, WORSE]))
                         for i in range(3)],
                "err": rng.random() < 0.2, "apply": rng.random() < 0.8}

    def f(c):
        target.write_text(original, encoding="utf-8")
        rows = [_row(n, t, h, cand) for n, t, h in c["rows"]]
        if c["err"]:
            rows = [{"name": "e", "error": "boom", "seconds": 0}]
        cur = {"total": c["cur"], "hard_failures": [], "terms": {}}
        return E.choose(rows, cur, target, "f", c["apply"])

    def holds(c, out):
        written = target.read_text(encoding="utf-8") != original
        assert written == out["written"]
        if c["err"]:
            assert out["best"] is None and "not_written" in out
            return
        # ranked: no worse than now, fewest failures, lowest score; but the first that may be written (no worse,
        # cheaper than now) goes ahead of the rest, even one with a failure the design already has
        ranked = sorted(c["rows"], key=lambda r: (len(r[2][1]), len(r[2][0]), r[1], r[0]))
        allowed = [r for r in ranked if not r[2][1] and r[1] < c["cur"]]
        best = (allowed or ranked)[0]
        assert out["best"]["name"] == best[0]
        should = c["apply"] and bool(allowed)
        assert ("worse than now" in out.get("not_written", "")) == (c["apply"] and bool(best[2][1]))
        assert out["written"] == should, (out, best)
        assert out["better_than_current"] == bool(allowed)
        if should:
            assert (Path(proj["project"]).parent / ".checkpoints" / out["checkpoint"]).is_dir()
        elif c["apply"]:
            assert out["not_written"]
    P.postcondition(f, gen, holds, seeds=range(25))
    # every candidate worse than now on a hard limit: the cheapest is still reported, nothing is written
    fixed = {"cur": 50.0, "rows": [("r0", 1.0, WORSE), ("r1", 2.0, (["unrouted"], ["unrouted"]))], "err": False,
             "apply": True}
    out = f(fixed)
    holds(fixed, out)
    assert out["best"]["name"] == "r0" and not out["written"] and "worse than now" in out["not_written"]
    # a hard failure the design already has, no worse: the better score is written
    kept = {"cur": 50.0, "rows": [("r0", 9.0, FAILS)], "err": False, "apply": True}
    out = f(kept)
    holds(kept, out)
    assert out["written"] and out["best"]["hard_failures"] == ["drc_errors"]
    # a clean candidate that scores worse than now ranks first but can't be written: the allowed one is
    mixed = {"cur": 900.0, "rows": [("a", 1000.0, CLEAN), ("c", 800.0, FAILS)], "err": False, "apply": True}
    out = f(mixed)
    holds(mixed, out)
    assert out["best"]["name"] == "c" and out["written"]
    # opened in KiCad while the search ran: refused, nothing written
    lock = target.parent / f"~{target.name}.lck"
    lock.write_text("", encoding="utf-8")
    try:
        f(kept)
    except RuntimeError as e:
        assert "open in KiCad" in str(e)
    else:
        raise AssertionError("written over a file open in KiCad")
    finally:
        lock.unlink()
    assert target.read_text(encoding="utf-8") == original


def test_scored_rows():
    """Mistake caught: an error row given a score (and so able to win), or extra fields lost."""
    cons = E.load(None, "pcb")
    assert E.scored({"name": "x", "error": "e"}, cons, {}) == {"name": "x", "error": "e", "seconds": None}
    r = E.scored({"name": "x", "counts": {"vias": 3}, "seconds": 1}, cons, {}, pcb="p")
    assert r["score"] == 3 and r["pcb"] == "p" and not r["rejected"] and r["terms"]["vias"]["count"] == 3


def test_run_all_reports_failures_and_refuses_other_modules(work):
    """Mistake caught: a crashing or missing worker taking the whole search down, a worker that is not an
    explore worker being run from a spec file, or a timed-out worker hanging the search."""
    specs = [{"worker": "kicad_mcp.explore.explore_core:no_such_function", "name": "a"},
             {"worker": "os:getcwd", "name": "b"},
             {"worker": "kicad_mcp.explore.explore_core:describe", "name": "c"},
             {"worker": "kicad_mcp.explore.explore_core:no_such_function", "name": "d", "timeout": 0}]
    out = E.run_all(specs, 2, work / "runs")
    assert [o["name"] for o in out] == ["a", "b", "c", "d"]
    assert "AttributeError" in out[0]["error"]
    assert "not an explore worker" in out[1]["error"]
    assert "TypeError" in out[2]["error"] or "KeyError" in out[2]["error"]
    assert "timed out" in out[3]["error"]
    assert all("seconds" in o for o in out)
    # a reused folder: an earlier run's result file is never read for a worker that failed this time
    (work / "runs" / "result-b.json").write_text('{"name": "b", "counts": {"vias": 0}}', encoding="utf-8")
    again = E.run_all(specs[1:2], 1, work / "runs")
    assert "error" in again[0] and "counts" not in again[0], again


def test_workers_start_where_python_ignores_pythonpath(work, monkeypatch):
    """Mistake caught: the worker finding kicad_mcp only through PYTHONPATH. KiCad's Windows python ignores
    it, so every candidate failed there with "No module named 'kicad_mcp'"."""
    if os.name != "nt":         # python -E ignores PYTHONPATH as KiCad's Windows python does
        exe = work / "python"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" -E "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
        monkeypatch.setattr(sys, "executable", str(exe))
    out = E.run_all([{"worker": "os:getcwd", "name": "a"}], 1, work / "runs")
    assert "not an explore worker" in out[0]["error"], out      # kicad_mcp's own answer: it was imported


def test_copy_design_copies_the_project_but_not_earlier_copies(work):
    """Mistake caught: a candidate missing the project's rules / libraries / constraints, or each run
    copying every earlier candidate inside the project (copies growing without end)."""
    import kicad_mcp.design.project as project
    proj = project.create_project(str(work), "t")
    pd = Path(proj["project"]).parent
    (pd / E.FILE).write_text("{}", encoding="utf-8")
    (pd / "notes.txt").write_text("x", encoding="utf-8")
    (pd / "lib").mkdir()                                  # a sub-folder that isn't a project: the design's own
    (pd / "lib" / "parts.kicad_sym").write_text("(kicad_symbol_lib)", encoding="utf-8")
    out = E.copy_design(proj["board"], pd / "explore" / "c1")
    assert out == (pd / "explore" / "c1" / Path(proj["board"]).name).resolve() and out.exists()
    got = {p.name for p in (pd / "explore" / "c1").rglob("*") if p.is_file()}
    assert {Path(proj["board"]).name, Path(proj["schematic"]).name, E.FILE} <= got and "notes.txt" not in got
    assert (pd / "explore" / "c1" / "lib" / "parts.kicad_sym").is_file()
    again = E.copy_design(proj["board"], pd / "explore" / "c2")
    assert not (again.parent / "explore").exists()
    import tempfile
    lone = Path(tempfile.mkdtemp(prefix="tw-lone-"))     # no .kicad_pro here or above: its own folder's files
    try:
        (lone / "a.kicad_sch").write_text("(kicad_sch)", encoding="utf-8")
        (lone / "b.kicad_sch").write_text("(kicad_sch b)", encoding="utf-8")
        out = E.copy_design(str(lone / "a.kicad_sch"), work / "lc")
        assert out.read_text(encoding="utf-8") == "(kicad_sch)" and (out.parent / "b.kicad_sch").exists()
    finally:
        shutil.rmtree(lone, ignore_errors=True)
