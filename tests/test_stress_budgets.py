"""stress._budgets: the power budget's verdicts. A missing load is never counted as a pass (it is 0 A in the
sums above it), a switcher with no sourced efficiency leaves the budget above it not checked, and a
regulator over i_max fails.  A stand-in run and tree (what check_stress made) in place of a schematic."""
from __future__ import annotations

from types import SimpleNamespace as NS

import kicad_mcp  # noqa: F401
from kicad_mcp import stress as ST


def _setup(findings=(), needs=(), buck_eff=0.85):
    """VIN (connector) -> U1 buck -> +5V -> U2 LDO -> +3V3, a chip U3 on +3V3."""
    vin, v5, v33 = frozenset(["VIN"]), frozenset(["+5V"]), frozenset(["+3V3"])
    parts = {"U1": {"value": "buck"}, "U2": {"value": "AMS1117-3.3"}, "U3": {"value": "MCU"}}
    it_parts = {"U1": {"kind": "buck", **({"eff": buck_eff} if buck_eff else {})}}
    b = NS(parts=parts, it={"parts": it_parts}, nets={"+3V3": [("U2", "2"), ("U3", "1")]})
    tree = NS(power={vin, v5, v33}, comp_of={"VIN": vin, "+5V": v5, "+3V3": v33},
              regs={"U1": {"vin": "VIN", "vout": "+5V", "kind": "buck"},
                    "U2": {"vin": "+5V", "vout": "+3V3", "kind": "linear"}})
    run = NS(b=b, findings=list(findings), needs=list(needs), waived={})
    return run, tree


def _f(check, part, ok=True):
    return {"check": check, "part": part, "ok": ok}


def test_every_load_given_and_within_rating_passes():
    run, tree = _setup([_f("reg_current", "U1"), _f("reg_current", "U2"), _f("linear_heat", "U2")])
    got = ST._budgets(run, tree)
    assert got["rail_loads"]["status"] == "passed" and got["regulator_budget"]["status"] == "passed", got
    assert got["regulator_heat"]["status"] == "partly checked" and "U1" in got["regulator_heat"]["why"], got


def test_a_missing_load_is_not_checked_and_names_the_chip_and_every_regulator_above_it():
    miss = {"check": "loads", "part": "+3V3", "power_path": True, "chips": ["U3"],
            "why": "rail +3V3 has no load given (U3 draw from it, ...)"}
    run, tree = _setup([_f("reg_current", "U1"), _f("reg_current", "U2")], [miss])
    got = ST._budgets(run, tree)
    assert got["rail_loads"]["status"] == "not checked" and "U3" in got["rail_loads"]["why"], got
    rb = got["regulator_budget"]
    assert rb["status"] == "not checked" and "U1" in rb["why"] and "U2" in rb["why"], rb   # U1 feeds U2


def test_a_switcher_without_a_sourced_efficiency_leaves_the_budget_above_it_unchecked():
    vin, v5, v12 = frozenset(["VIN"]), frozenset(["+5V"]), frozenset(["+12V"])
    run, tree = _setup([_f("reg_current", "U1"), _f("reg_current", "U2")])
    # U1 (linear) 12 V -> 5 V feeds U2, a buck with no eff, 5 V -> 3.3 V
    tree.regs = {"U1": {"vin": "+12V", "vout": "+5V", "kind": "linear"},
                 "U2": {"vin": "+5V", "vout": "+3V3", "kind": "buck"}}
    tree.comp_of["+12V"] = v12
    tree.power |= {v12}
    run.b.it["parts"] = {"U2": {"kind": "buck"}}
    rb = ST._budgets(run, tree)["regulator_budget"]
    assert rb["status"] == "partly checked" and rb["passed"] is None, rb        # U2 itself is judged
    assert rb["why"] == "U1: no efficiency for U2 below it", rb


def test_a_regulator_over_its_rating_fails():
    run, tree = _setup([_f("reg_current", "U1"), _f("reg_current", "U2", ok=False)])
    assert ST._budgets(run, tree)["regulator_budget"]["status"] == "failed"


def test_no_regulator_is_doesnt_apply_not_passed():
    run, tree = _setup()
    tree.regs = {}
    got = ST._budgets(run, tree)
    assert got["regulator_budget"]["status"] == "doesn't apply" and got["regulator_budget"]["passed"] is None
