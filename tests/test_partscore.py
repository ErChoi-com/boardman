"""The part scorer (partscore/) picks the cheapest part that does the job well, from data it is
given, never from numbers or suppliers written into its code, and never a part the user's
constraints rule out.

Why: the formula score = pass_worst * E * R / C has eight known ways to pick the wrong part
(penny parts, zero headroom, per-listing fees, coupled parts, missing data, lower-is-better
specs, double counting, obsolete parts). Each has a test here that fails if its fix is taken
out, plus the weight-sensitivity check, the user-constraint filter, and the rule that suppliers,
fees, prices and thresholds come only from config.

Runs without KiCad:  python tests/run_tests.py partscore
"""
from __future__ import annotations

import ast
import copy
import json
import random
import re
from pathlib import Path

from quality import properties as P

from partscore import ConfigError, load_config, run
from partscore.config import validate_profile
from partscore.suppliers import SnapshotInfo, SupplierAdapter, _offer_from, capture

PKG = Path(__file__).resolve().parents[1] / "partscore"


# ----------------------------------------------------------------------------- test doubles
class DictSupplier(SupplierAdapter):
    """A supplier whose offers are given inline in config params: proves adapters are pluggable."""

    def __init__(self, name, offers=None, as_of="2026-01-01", currency=None, parts=None, **kw):
        super().__init__(name, **kw)
        self._offers, self._as_of, self._cur, self._parts = offers or {}, as_of, currency, parts or {}

    def offers(self, parts):
        return {p: _offer_from(self.name, p, self._offers[p], self._cur) for p in parts if p in self._offers}

    def attributes(self, parts):
        return {p: self._parts[p] for p in parts if p in self._parts}

    def snapshot_info(self):
        return SnapshotInfo(self.name, self._as_of, "test", "t" * 16)


CHECK_CALLS: list = []


def check_calls() -> list:
    """The calls recorded by the copy of this module that the scorer imported by dotted path
    (a test runner may have loaded this file under another name)."""
    import importlib
    return importlib.import_module("test_partscore").CHECK_CALLS


def limit_check(parts, params):
    """Group check for tests: the inductor's isat must cover params['ipk'] and the cap must have
    at least params['c_min']."""
    CHECK_CALLS.append({r: p["_part"] for r, p in parts.items()})
    ok = parts["L1"]["saturation_current"] >= params["ipk"] and parts["C1"]["capacitance"] >= params["c_min"]
    return {"ok": ok, "message": "ok" if ok else "isat or capacitance too low", "metrics": {}}


def offer(price, stock=100000, tier="basic", lifecycle="active", **kw):
    return {"price_breaks": [[1, price]], "stock": stock, "tier": tier, "lifecycle": lifecycle, **kw}


def cfg(offers, profiles=None, fees=None, **over):
    """A complete config with no built-in layers: everything the scorer reads is right here."""
    c = {
        "order": {"boards": 5, "currency": "USD"},
        "scoring": {"u_floor": 0.1, "missing_soft_u": 0.25, "close_call_ratio": 0.1, "sensitivity_delta": 0.2,
                    "group_top_k": 3, "group_max_combos": 50, "max_bom_passes": 6, "factor_floor": 0.0},
        "lifecycle": {"allowed": ["active"], "unknown": "flag"},
        "stock": {"min_cover": 1.0, "comfortable_cover": 20.0, "penalty_weight": 0.5, "unknown": "flag"},
        "snapshot": {"max_age_days": 30},
        "fx": {},
        "checks": {"limit": {"fn": "test_partscore:limit_check", "params": {}}},
        "suppliers": {"t": {"adapter": "test_partscore:DictSupplier", "params": {"offers": offers},
                            "fees": fees if fees is not None else {
                                "currency": "USD", "per_order": 0, "per_listing_by_tier": {"basic": 0, "extended": 3.0},
                                "per_joint_by_mount": {"smt": 0.0016}, "default_mount": "smt", "default_pins": 2}}},
        "profiles": profiles or {"thing": PROFILE},
    }
    for k, v in over.items():
        c[k] = v
    return load_config(c, builtin=False)


PROFILE = {"specs": {
    "current": {"factor": "E", "direction": "higher", "target_margin": 0.5, "weight": 0.5},
    "loss": {"factor": "E", "direction": "lower", "target_margin": 1.0, "weight": 0.5, "hard": False},
    "volts": {"factor": "R", "direction": "higher", "target_margin": 1.0, "weight": 1.0},
}}
NEED = {"current": 1.0, "loss": 0.1, "volts": 10}
GOOD = {"current": 1.5, "loss": 0.05, "volts": 20}


def req(lines, parts, groups=None):
    r = {"board": "t", "lines": lines, "parts": parts}
    if groups:
        r["groups"] = groups
    return r


def line(ref, cands, need=NEED, ptype="thing", qty=1, **kw):
    return {"ref": ref, "type": ptype, "qty": qty, "need": need,
            "candidates": [{"part": p, "supplier": "t"} for p in cands], **kw}


def row(res, ref, part):
    ln = next(x for x in res["lines"] if x["ref"] == ref)
    return next(r for r in ln["ranking"] if r["part"] == part)


def pick(res, ref):
    return next(x for x in res["lines"] if x["ref"] == ref)["pick"]


# ----------------------------------------------------------------------------- edge case 1: penny parts
def test_penny_parts_dont_dominate(work):
    """A 0.05 cent part must not score twice a 0.1 cent part for a difference nobody would
    notice. Mistake caught: dropping the per-joint assembly cost from C (ratio becomes 2)."""
    parts = {"A": dict(GOOD), "B": dict(GOOD)}
    r = req([line("R1", ["A", "B"])], parts)
    res = run(cfg({"A": offer(0.0005), "B": offer(0.001)}), r)
    ratio = row(res, "R1", "A")["score"] / row(res, "R1", "B")["score"]
    assert pick(res, "R1") == "A" and ratio < 1.3, ratio
    fees = {"currency": "USD", "per_listing_by_tier": {"basic": 0}, "per_joint_by_mount": {}}
    bare = run(cfg({"A": offer(0.0005), "B": offer(0.001)}, fees=fees), r)
    assert abs(row(bare, "R1", "A")["score"] / row(bare, "R1", "B")["score"] - 2) < 1e-9, "test can't see the fix"


# ----------------------------------------------------------------------------- edge case 2: zero headroom
def test_part_rated_exactly_at_the_limit_scores_above_zero(work):
    """Rated exactly at the requirement: passes, so it must score above a failed part (0).
    Mistake caught: no floor on u, so E = 0 and the passing part looks like a failure."""
    parts = {"EXACT": {"current": 1.0, "loss": 0.1, "volts": 10}, "SHORT": {"current": 0.9, "loss": 0.05, "volts": 20}}
    res = run(cfg({"EXACT": offer(0.01), "SHORT": offer(0.001)}), req([line("X1", ["EXACT", "SHORT"])], parts))
    ex, sh = row(res, "X1", "EXACT"), row(res, "X1", "SHORT")
    assert ex["pass"] and ex["score"] > 0 and not sh["pass"] and sh["score"] == 0
    assert all(s["u"] == 0.1 for s in ex["specs"] if s["u"] is not None)
    assert pick(res, "X1") == "EXACT"


def test_a_passing_part_with_no_second_source_still_scores(work):
    """A part that passes every limit but has nothing to back it up (R would be 0) still scores
    above zero and above a failed part, at the floor set in config. Mistake caught: one empty
    factor zeroing a part that does the job."""
    prof = {"specs": {"current": PROFILE["specs"]["current"],
                      "supply": {"factor": "R", "kind": "second_source", "target": 2, "weight": 1.0}}}
    parts = {"ONLY": {"current": 1.5, "footprint": "A"}, "BAD": {"current": 0.5, "footprint": "B"}}
    offers = {"ONLY": offer(0.05), "BAD": offer(0.01)}
    r = req([line("X1", ["ONLY", "BAD"], need={"current": 1.0}, ptype="p")], parts)
    zero = run(cfg(offers, profiles={"p": prof}), r)
    assert row(zero, "X1", "ONLY")["score"] == 0, "the test sees the empty factor"
    floored = cfg(offers, profiles={"p": prof})
    floored["scoring"]["factor_floor"] = 0.1
    res = run(floored, r)
    only = row(res, "X1", "ONLY")
    assert only["pass"] and only["R"] == 0.1 and only["score"] > 0 and pick(res, "X1") == "ONLY"
    assert row(res, "X1", "BAD")["score"] == 0


# ----------------------------------------------------------------------------- edge case 3: fees per listing, order size
def test_listing_fee_is_charged_once_per_listing_across_the_bom(work):
    """Two lines using the same extended listing pay its fee once, and that sharing can change
    the second line's pick. Mistake caught: charging the fee per line."""
    parts = {"EXT": dict(GOOD), "BAS": dict(GOOD)}
    offers = {"EXT": offer(0.02, tier="extended"), "BAS": offer(0.03, tier="basic")}
    r = req([line("A", ["EXT"]), line("B", ["EXT", "BAS"])], parts)
    res = run(cfg(offers), r)
    assert pick(res, "A") == "EXT" and pick(res, "B") == "EXT"   # alone, B would take BAS (fee 3/5 per board)
    assert res["bom"]["listing_fees_total"] == 3.0 and res["bom"]["listings"] == 1
    alone = run(cfg(offers), req([line("B", ["EXT", "BAS"])], parts))
    assert pick(alone, "B") == "BAS"


def test_order_size_can_flip_the_winner(work):
    """An extended part with a cheap unit price loses at 5 boards (fee spread thin) and wins at
    500. Mistake caught: costing a part per unit without the order size."""
    parts = {"EXT": dict(GOOD), "BAS": dict(GOOD)}
    offers = {"EXT": offer(0.01, tier="extended"), "BAS": offer(0.05, tier="basic")}
    r = req([line("A", ["EXT", "BAS"])], parts)
    assert pick(run(cfg(offers), r, boards=5), "A") == "BAS"
    assert pick(run(cfg(offers), r, boards=500), "A") == "EXT"


# ----------------------------------------------------------------------------- edge case 4: coupled parts
def test_coupled_parts_are_scored_together_and_rechecked(work):
    """The cheapest inductor passes on its own but fails the circuit check with any capacitor;
    the group must pick a passing pair, and the check must run on the final pair. Mistake
    caught: ranking group lines one by one."""
    ind = {"specs": {"isat": {"factor": "E", "direction": "higher", "attr": "saturation_current",
                              "target_margin": 0.5, "weight": 1.0}}}
    cap = {"specs": {"cap": {"factor": "E", "direction": "higher", "attr": "capacitance",
                             "target_margin": 0.5, "weight": 1.0}}}
    parts = {"Lcheap": {"saturation_current": 2.9}, "Lgood": {"saturation_current": 3.5},
             "C1a": {"capacitance": 22}, "C1b": {"capacitance": 47}}
    offers = {"Lcheap": offer(0.05), "Lgood": offer(0.30), "C1a": offer(0.01), "C1b": offer(0.02)}
    r = req([line("L1", ["Lcheap", "Lgood"], need={"isat": 2.0}, ptype="ind", group="out"),
             line("C1", ["C1a", "C1b"], need={"cap": 20}, ptype="cap", group="out")],
            parts, groups={"out": {"check": "limit", "params": {"ipk": 3.0, "c_min": 20}}})
    check_calls().clear()
    res = run(cfg(offers, profiles={"ind": ind, "cap": cap}), r)
    assert pick(res, "L1") == "Lgood"
    g = res["groups"][0]
    assert g["ok"] and check_calls()[-1] == {"L1": "Lgood", "C1": pick(res, "C1")}
    solo = run(cfg(offers, profiles={"ind": ind, "cap": cap}),
               req([line("L1", ["Lcheap", "Lgood"], need={"isat": 2.0}, ptype="ind")], parts))
    assert pick(solo, "L1") == "Lcheap", "without the group the cheap inductor wins: the test sees the coupling"


def test_group_check_is_not_reported_ok_when_no_pair_passes(work):
    """When no inductor and capacitor pair passes the circuit check, the group says so and the
    lines have no winner. Mistake caught: reporting the check as ok on parts that fail it."""
    ind = {"specs": {"isat": {"factor": "E", "direction": "higher", "attr": "saturation_current",
                              "target_margin": 0.5, "weight": 1.0}}}
    cap = {"specs": {"cap": {"factor": "E", "direction": "higher", "attr": "capacitance",
                             "target_margin": 0.5, "weight": 1.0}}}
    parts = {"L": {"saturation_current": 2.5}, "C": {"capacitance": 47}}
    r = req([line("L1", ["L"], need={"isat": 2.0}, ptype="ind", group="out"),
             line("C1", ["C"], need={"cap": 20}, ptype="cap", group="out")],
            parts, groups={"out": {"check": "limit", "params": {"ipk": 3.0, "c_min": 20}}})
    res = run(cfg({"L": offer(0.1), "C": offer(0.01)}, profiles={"ind": ind, "cap": cap}), r)
    g = res["groups"][0]
    assert not g["ok"] and g["message"].startswith("not run")
    assert all(x["score"] == 0 for x in res["lines"])


# ----------------------------------------------------------------------------- edge case 5: missing data
def test_missing_data_on_a_hard_limit_fails_and_on_a_soft_spec_is_cautious(work):
    """Missing data that feeds a hard limit fails the part; missing soft data scores with the
    cautious default and is flagged. Mistakes caught: missing counted as 0 (good parts lose)
    or as 1 (unknown parts win)."""
    parts = {"NOCUR": {"loss": 0.05, "volts": 20}, "NOLOSS": {"current": 1.5, "volts": 20},
             "FULL": dict(GOOD)}
    res = run(cfg({p: offer(0.01) for p in parts}), req([line("X", list(parts))], parts))
    nc, nl, full = row(res, "X", "NOCUR"), row(res, "X", "NOLOSS"), row(res, "X", "FULL")
    assert not nc["pass"] and any("missing data: current" in m for m in nc["reasons"])
    assert nl["pass"] and any("missing data: loss" in m for m in nl["flags"])
    assert next(s["u"] for s in nl["specs"] if s["spec"] == "loss") == 0.25
    assert full["score"] > nl["score"] > 0


# ----------------------------------------------------------------------------- edge case 6: lower is better
def test_lower_is_better_specs_point_the_right_way(work):
    """Lower loss must raise E, and loss above the limit must not pass as headroom. Mistake
    caught: rated/required used for every spec."""
    parts = {"LOW": {"current": 1.5, "loss": 0.02, "volts": 20}, "HIGH": {"current": 1.5, "loss": 0.09, "volts": 20},
             "OVER": {"current": 1.5, "loss": 0.2, "volts": 20}}
    res = run(cfg({p: offer(0.01) for p in parts}), req([line("X", list(parts))], parts))
    assert row(res, "X", "LOW")["E"] > row(res, "X", "HIGH")["E"]
    over = row(res, "X", "OVER")
    assert next(s["u"] for s in over["specs"] if s["spec"] == "loss") == 0.0
    assert any("loss below want" in f for f in over["flags"])
    hard = copy.deepcopy(PROFILE)
    hard["specs"]["loss"]["hard"] = True
    res2 = run(cfg({p: offer(0.01) for p in parts}, profiles={"thing": hard}), req([line("X", list(parts))], parts))
    assert not row(res2, "X", "OVER")["pass"]


# ----------------------------------------------------------------------------- edge case 7: double counting
def test_one_attribute_cannot_feed_two_factors(work):
    """A current rating in both E (headroom) and R (derating) is weighed twice. Mistake caught:
    profiles accepted without checking that each attribute feeds one spec."""
    bad = {"specs": {"cur_e": {"factor": "E", "direction": "higher", "attr": "current", "target_margin": 0.5, "weight": 1},
                     "cur_r": {"factor": "R", "direction": "higher", "attr": "current", "target_margin": 1, "weight": 1}}}
    try:
        validate_profile("bad", bad)
    except ConfigError as e:
        assert "feeds both" in str(e)
    else:
        raise AssertionError("double-counted attribute accepted")
    for name, prof in load_config()["profiles"].items():  # the shipped profiles obey it
        validate_profile(name, prof)


# ----------------------------------------------------------------------------- edge case 8: lifecycle, dated snapshots
def test_obsolete_part_never_wins_and_unknown_lifecycle_follows_config(work):
    """An obsolete part fails however cheap and strong; unknown lifecycle fails or is flagged as
    config says. Mistake caught: lifecycle not checked."""
    parts = {"OLD": {"current": 3, "loss": 0.01, "volts": 50}, "NEW": dict(GOOD), "UNK": dict(GOOD)}
    offers = {"OLD": offer(0.0001, lifecycle="obsolete"), "NEW": offer(0.02),
              "UNK": {"price_breaks": [[1, 0.01]], "stock": 100000, "tier": "basic"}}
    r = req([line("X", list(parts))], parts)
    res = run(cfg(offers), r)
    assert not row(res, "X", "OLD")["pass"] and pick(res, "X") == "UNK"
    assert any("lifecycle unknown" in f for f in row(res, "X", "UNK")["flags"])
    strict = run(cfg(offers, lifecycle={"allowed": ["active"], "unknown": "fail"}), r)
    assert pick(strict, "X") == "NEW"


def test_one_obsolete_report_fails_a_part_even_when_another_source_is_silent_or_active(work):
    """Sources disagree about lifecycle (one supplier page silent or active, another lists the
    part obsolete): the part fails, and the reason names the source. Mistake caught: keeping
    only one lifecycle value, so a silent or newer page hides an obsolete listing and the
    cheaper old part wins."""
    parts = {"OLD": dict(GOOD), "NEW": dict(GOOD), "OLD2": {**GOOD, "lifecycle": "obsolete"}}
    offers = {"OLD": offer(0.01, lifecycle=[{"state": "active", "source": "shop A", "as_of": "2026-12-16"},
                                            {"state": "obsolete", "source": "shop B", "as_of": "2026-10"}]),
              "NEW": offer(0.02),
              "OLD2": offer(0.005)}  # the offer says active, the part data says obsolete
    res = run(cfg(offers), req([line("X", list(parts))], parts))
    old = row(res, "X", "OLD")
    assert not old["pass"] and any("obsolete" in w and "shop B" in w for w in old["reasons"])
    assert not row(res, "X", "OLD2")["pass"]
    assert pick(res, "X") == "NEW"
    cons = cfg(offers, constraints=[{"attr": "_lifecycle", "eq": "active"}])
    assert pick(run(cons, req([line("X", list(parts))], parts)), "X") == "NEW"


def test_runs_are_repeatable_and_stale_snapshots_are_flagged(work):
    """Same snapshot and config give the same answer, and the answer names the snapshot.
    Mistake caught: reading the clock or live data inside the scorer."""
    parts = {"A": dict(GOOD), "B": dict(GOOD)}
    c = cfg({"A": offer(0.01), "B": offer(0.012)})
    r = req([line("X", ["A", "B"])], parts)
    a, b = run(c, r), run(c, r)
    assert json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)
    assert a["snapshots"][0]["as_of"] == "2026-01-01" and a["as_of"] == "2026-01-01" and not a["flags"]
    late = run(c, r, as_of="2026-03-01")
    assert late["snapshots"][0]["stale"] and any("days old" in f for f in late["flags"])


def test_worst_case_is_what_must_pass(work):
    """22 uF on paper that keeps 40% at its working voltage fails a 15 uF need. Mistake caught:
    checking typical values."""
    parts = {"SMALL": {"capacitance": 22, "dc_bias_retention": 0.4}, "BIG": {"capacitance": 22, "dc_bias_retention": 0.8}}
    prof = {"specs": {"capacitance": {"factor": "E", "direction": "higher", "target_margin": 0.5, "weight": 1,
                                      "worst_case": ["dc_bias_retention"]}}}
    res = run(cfg({"SMALL": offer(0.01), "BIG": offer(0.02)}, profiles={"cap": prof}),
              req([line("C", ["SMALL", "BIG"], need={"capacitance": 15}, ptype="cap")], parts))
    assert not row(res, "C", "SMALL")["pass"] and pick(res, "C") == "BIG"


# ----------------------------------------------------------------------------- weight sensitivity
def test_weight_nudges_flag_judgment_calls(work):
    """Two parts that trade current against loss: a 20% weight change flips the winner, so the
    line must be flagged; a part better on everything must not be. Mistake caught: reporting a
    winner as if the weights were exact."""
    parts = {"CUR": {"current": 1.5, "loss": 0.1, "volts": 20}, "LOSS": {"current": 1.0, "loss": 0.05, "volts": 20},
             "BEST": {"current": 1.5, "loss": 0.05, "volts": 20}, "WORSE": {"current": 1.2, "loss": 0.09, "volts": 20}}
    offers = {p: offer(0.01) for p in parts}
    close = run(cfg(offers), req([line("X", ["CUR", "LOSS"])], parts))
    ln = close["lines"][0]
    assert ln["weight_sensitive"] and ln["close_call"]
    clear = run(cfg(offers), req([line("X", ["BEST", "WORSE"])], parts))
    assert not clear["lines"][0]["weight_sensitive"] and not clear["lines"][0]["close_call"]


# ----------------------------------------------------------------------------- user constraints
def test_constrained_out_parts_never_win(work):
    """Whatever its price and ratings, a part that breaks a user constraint is never picked,
    never ranked, and is listed with the reason. Mistake caught: constraints applied as a score
    penalty (a cheap enough part would win) or not at all."""
    rng = random.Random(7)
    for seed in range(40):
        parts, offers = {}, {}
        for i in range(5):
            p = f"P{i}"
            parts[p] = {"current": rng.uniform(1.0, 4), "loss": rng.uniform(0.01, 0.1), "volts": rng.uniform(10, 60),
                        "footprint": rng.choice(["0603", "0805"])}
            offers[p] = offer(rng.uniform(0.0001, 0.1), tier=rng.choice(["basic", "extended"]))
        rule = rng.choice([{"attr": "footprint", "eq": "0603"}, {"attr": "_tier", "in": ["basic"]},
                           {"attr": "volts", "min": 30}, {"attr": "_unit_price", "max": 0.05}])
        res = run(cfg(offers, constraints=[rule]), req([line("X", list(parts))], parts))
        ln = res["lines"][0]
        bad = {f["part"] for f in ln["filtered"]}
        assert not bad & {r["part"] for r in ln["ranking"]}, (seed, rule)
        assert ln["pick"] not in bad, (seed, rule)
        if len(bad) == len(parts):
            assert ln["pick"] is None and any("filtered out" in f for f in res["flags"])


def test_constraint_on_unknown_attribute_filters_and_line_cost_cap_holds(work):
    """A part with no value for a constrained attribute is filtered (an unknown can't be shown
    to meet the rule), and a cost cap per board rules out a part however strong. Mistake caught:
    missing attribute treated as meeting the constraint."""
    parts = {"NOFP": {"current": 4, "loss": 0.01, "volts": 60}, "OK": dict(GOOD, footprint="0603"),
             "PRICEY": {"current": 4, "loss": 0.01, "volts": 60, "footprint": "0603"}}
    offers = {"NOFP": offer(0.001), "OK": offer(0.02), "PRICEY": offer(0.5)}
    r = req([line("X", list(parts), constraints=[{"attr": "_line_cost", "max": 0.1, "why": "budget"}])], parts)
    res = run(cfg(offers, constraints=[{"attr": "footprint", "eq": "0603"}]), r)
    ln = res["lines"][0]
    assert ln["pick"] == "OK"
    assert any("footprint unknown" in m for f in ln["filtered"] if f["part"] == "NOFP" for m in f["reasons"])
    assert "budget" in row(res, "X", "PRICEY")["cost"]["constraint"] and row(res, "X", "PRICEY")["score"] == 0


def test_constrained_part_never_enters_a_group(work):
    """A group can't pick a filtered part to make its check pass. Mistake caught: group combos
    built from every candidate."""
    ind = {"specs": {"isat": {"factor": "E", "direction": "higher", "attr": "saturation_current",
                              "target_margin": 0.5, "weight": 1.0}}}
    cap = {"specs": {"cap": {"factor": "E", "direction": "higher", "attr": "capacitance",
                             "target_margin": 0.5, "weight": 1.0}}}
    parts = {"Lext": {"saturation_current": 5}, "Lbas": {"saturation_current": 3.2},
             "C1a": {"capacitance": 22}}
    offers = {"Lext": offer(0.01, tier="extended"), "Lbas": offer(0.3), "C1a": offer(0.01)}
    r = req([line("L1", ["Lext", "Lbas"], need={"isat": 2.0}, ptype="ind", group="out"),
             line("C1", ["C1a"], need={"cap": 20}, ptype="cap", group="out")],
            parts, groups={"out": {"check": "limit", "params": {"ipk": 3.0, "c_min": 20}}})
    check_calls().clear()
    res = run(cfg(offers, profiles={"ind": ind, "cap": cap},
                  constraints=[{"attr": "_tier", "eq": "basic", "why": "basic parts only"}]), r)
    assert pick(res, "L1") == "Lbas" and res["groups"][0]["ok"]
    assert check_calls() and all(c["L1"] != "Lext" for c in check_calls())


# ----------------------------------------------------------------------------- nothing mutable in code
SUPPLIER_WORDS = re.compile(r"jlc|lcsc|mouser|digi-?key|arrow|farnell|newark|tme\b|rs ?components|usd\b", re.I)


def test_no_settings_or_suppliers_in_the_scorer_code(work):
    """The scorer's code holds no number but 0 and 1 and names no supplier or currency: fees,
    prices, thresholds and suppliers live in config. Mistake caught: a fee or threshold typed
    into the code. checks.py holds circuit formulas, so only the supplier rule applies there."""
    for p in sorted(PKG.glob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body
                and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or id(node) in docs:
                continue
            if isinstance(node.value, str) and SUPPLIER_WORDS.search(node.value):
                raise AssertionError(f"{p.name}:{node.lineno} names a supplier or currency: {node.value!r}")
            if p.name != "checks.py" and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                assert node.value in (0, 1), f"{p.name}:{node.lineno} has the number {node.value!r} in code"


def test_a_lines_cost_is_the_sum_worked_out_by_hand(work):
    """Per board, in the order's currency: qty x the unit price of the largest break not above what the order needs x the rate,
    the pads' assembly fee, the listing fee shared by the boards, and up to half as much again when the stock hardly covers the order.
    Catches: divided by the rate, the break at exactly the quantity missed (or taken one early), short stock rewarded, the
    quantity of one board priced for the whole order, a fee's currency forgotten, for a tier by name or for every other one."""
    def gen(rng):
        first = rng.choice([1, 5, 10])
        at = sorted({first, *rng.sample([20, 50, 100, 200, 500, 1000], 3)})
        price = sorted((round(rng.uniform(0.01, 2), 4) for _ in at), reverse=True)
        qty, boards = rng.randint(1, 4), rng.choice([5, 10, 25, 50, 100])
        units = qty * boards
        if rng.random() < 0.6:          # a break at the very quantity, or one beside it
            at = sorted({first, units + rng.choice([-1, 0, 0, 1]), 5000} - {0})
            price = price[:len(at)]
        return {"breaks": [list(b) for b in zip(at, price)], "qty": qty, "boards": boards, "rate": rng.choice([0.14, 1.0, 1.08, 7.1]),
                "fee_rate": rng.choice([0.5, 2.0]), "tier": rng.choice(["basic", "extended", "another"]), "stock": round(units * rng.choice([1, 1.5, 4, 10, 20, 90]))}

    def check(c):
        fees = {"currency": "FEE", "per_order": 0, "per_listing_by_tier": {"basic": 0, "extended": 3.0, "*": 4.0},
                "per_joint_by_mount": {"smt": 0.0016}, "default_mount": "smt", "default_pins": 2}
        conf = cfg({"A": {"price_breaks": c["breaks"], "currency": "CNY", "stock": c["stock"], "tier": c["tier"], "lifecycle": "active"}}, fees=fees,
                   order={"boards": c["boards"], "currency": "USD"}, fx={"CNY": c["rate"], "FEE": c["fee_rate"]})
        got = row(run(conf, req([line("X", ["A"], qty=c["qty"])], {"A": dict(GOOD)})), "X", "A")
        units = c["qty"] * c["boards"]
        unit = [p for q, p in c["breaks"] if q <= units or q == c["breaks"][0][0]][-1]
        want = c["qty"] * unit * c["rate"] + c["qty"] * 2 * 0.0016 * c["fee_rate"] + {"basic": 0, "extended": 3.0, "another": 4.0}[c["tier"]] * c["fee_rate"] / c["boards"]
        cover = c["stock"] / units      # half as much again at a cover of 1, nothing more from 20 on
        want *= 1 + 0.5 * min(max((20 - cover) / 19, 0), 1)
        assert abs(got["cost"]["unit_price"] - unit * c["rate"]) < 1e-9 and abs(got["C"] - want) < 1e-9 * max(want, 1), (got["cost"], unit, want)
    P.for_all(gen, check, seeds=range(150))


def test_of_two_equal_parts_the_one_in_good_stock_wins(work):
    """Same price, same figures: short stock is a cost, never a bonus."""
    for good, short in (("A", "B"), ("B", "A")):
        conf = cfg({good: offer(0.1, stock=100_000), short: offer(0.1, stock=6)})
        res = run(conf, req([line("X", ["A", "B"])], {"A": dict(GOOD), "B": dict(GOOD)}))
        assert pick(res, "X") == good and row(res, "X", short)["C"] > row(res, "X", good)["C"]


def test_a_new_supplier_and_fee_need_only_config(work):
    """A supplier the code has never heard of, with its own currency and an odd fee tier, is
    picked up from config alone, and changing the fee changes the pick. Mistake caught: fees or
    supplier names looked up in code."""
    parts = {"Z1": dict(GOOD), "Z2": dict(GOOD)}
    offers = {"Z1": offer(0.04, tier="gold"), "Z2": offer(0.06, tier="lead")}
    sup = {"zork": {"adapter": "test_partscore:DictSupplier",
                    "params": {"offers": offers, "as_of": "2026-02-02", "currency": "ZRK"},
                    "fees": {"currency": "ZRK", "per_order": 11, "per_listing_by_tier": {"gold": 7.77, "lead": 0},
                             "per_joint_by_mount": {"smt": 0.002}, "default_mount": "smt", "default_pins": 2}}}
    r = {"board": "z", "parts": parts,
         "lines": [{"ref": "X", "type": "thing", "qty": 1, "need": NEED,
                    "candidates": [{"part": "Z1", "supplier": "zork"}, {"part": "Z2", "supplier": "zork"}]}]}
    base = dict(order={"boards": 1000, "currency": "EUR"}, fx={"ZRK": 0.5})
    c1 = cfg({}, **base)
    c1["suppliers"] = sup
    res = run(c1, r)
    assert res["currency"] == "EUR" and res["snapshots"][0]["supplier"] == "zork"
    assert pick(res, "X") == "Z1"
    c2 = copy.deepcopy(c1)
    c2["suppliers"]["zork"]["fees"]["per_listing_by_tier"]["gold"] = 777
    res2 = run(c2, r)
    assert pick(res2, "X") == "Z2"
    assert abs(res["bom"]["listing_fees_total"] - 7.77 * 0.5) < 1e-9 and res["bom"]["per_order_fees"] == 5.5


def test_missing_setting_is_an_error_not_a_silent_default(work):
    """A config without a setting the scorer needs fails naming it. Mistake caught: a fallback
    number in code."""
    c = cfg({"A": offer(0.01)})
    del c["scoring"]["u_floor"]
    try:
        run(c, req([line("X", ["A"])], {"A": {"current": 1.0, "loss": 0.05, "volts": 20}}))
    except ConfigError as e:
        assert "scoring.u_floor" in str(e) or "u_floor" in str(e)
    else:
        raise AssertionError("ran without u_floor")


def test_snapshot_files_round_trip_and_config_paths_are_relative(work):
    """capture() writes what an adapter says as a dated snapshot that SnapshotSupplier reads
    back, with a config file's relative path resolved from its own folder."""
    src = DictSupplier("s", offers={"A": offer(0.01, extra_note="x")}, as_of="2026-05-05", parts={"A": dict(GOOD)})
    snap = capture(src, ["A"], "2026-05-05", "test", work / "snap.json")
    conf = work / "c.json"
    conf.write_text(json.dumps({"suppliers": {"s": {"adapter": "partscore.suppliers:SnapshotSupplier",
                                                    "params": {"path": "snap.json"},
                                                    "fees": {"per_listing_by_tier": {"basic": 0}}}},
                                "profiles": {"thing": PROFILE}}))
    c = load_config(conf)
    assert c["suppliers"]["s"]["params"]["path"] == str(snap.resolve())
    res = run(c, {"lines": [{"ref": "X", "type": "thing", "qty": 1, "need": NEED,
                             "candidates": [{"part": "A", "supplier": "s"}]}]})
    assert res["lines"][0]["pick"] == "A" and res["snapshots"][0]["as_of"] == "2026-05-05"
    assert row(res, "X", "A")["offer_notes"] == {"extra_note": "x"}
