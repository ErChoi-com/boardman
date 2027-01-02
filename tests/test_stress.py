"""check_stress reports every power-path part's stress as the textbook formula applied to the parts
drawn and the loads given, and fails exactly when a part goes past its derated rating.

A stress check that signs off an overloaded part is worse than none. The usual ways to get it
wrong: a power tree walked wrongly (an LDO's input current left off its buck's load, a fuse
charged with the wrong side's current, a load counted twice), a buck's input current taken at
nominal input instead of minimum, an inductor's tolerance or the catch diode's drop forgotten,
caps judged at nominal rails instead of the maximum, a polarised cap fitted backwards passing, an
unknown rating on a power-path part quietly passing, a looser derating that fails less. Every
number here is worked out by hand from the circuit and the intent, not from the module.

One schematic per test, built with the schematic tools: VRAW -> F1 (polyfuse) -> +12V -> U1
LM2596S-5 (L1, D1 catch diode, C1 in, C2 out) -> +5V -> U2 AMS1117-3.3 -> +3V3 (C3), D2 TVS on
+12V. Each case only changes the intent, so kicad-cli runs once per test; ngspice once per case.
"""
from __future__ import annotations

import math

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project

ALLOWED = (ValueError, TypeError, KeyError)
TA = 40.0   # stress.AMBIENT_C_MAX, written out: the test must notice it changing
RAILS = {"+12V": {"nom": 12, "min": 10, "max": 14}, "+5V": {"nom": 5, "min": 4.8, "max": 5.2},
         "+3V3": {"nom": 3.3, "min": 3.2, "max": 3.4}}
L1_H, L_TOL = 33e-6, 0.2
_n = [0]


def _S():
    from kicad_mcp.checks import stress  # late: written alongside this test
    return stress


def _new(work, name="s"):
    _n[0] += 1
    return create_project(str(work / f"{name}{_n[0]}"), name)["schematic"]


def _chain(work, c2="220u 16V", c2_flipped=False, tvs="SMBJ16A", fuse="2A"):
    sch = _new(work, "chain")
    A = SC.add_symbol
    A(sch, "Device:Polyfuse", 40, 40, ref="F1", value=fuse, footprint="Fuse:Fuse_1812_4532Metric")
    SC.label_pin(sch, "F1.1", "VRAW")
    SC.connect_power(sch, "F1.2", "+12V")
    A(sch, "Device:D_TVS", 40, 90, ref="D2", value=tvs, footprint="Diode_SMD:D_SMB")
    SC.connect_power(sch, "D2.1", "+12V")
    SC.connect_power(sch, "D2.2", "GND")
    A(sch, "Device:C_Polarized", 70, 90, ref="C1", value="100u 25V",
      footprint="Capacitor_THT:CP_Radial_D8.0mm_P3.50mm")
    SC.connect_power(sch, "C1.1", "+12V")
    SC.connect_power(sch, "C1.2", "GND")
    A(sch, "Regulator_Switching:LM2596S-5", 110, 50, ref="U1", value="LM2596S-5",
      footprint="Package_TO_SOT_SMD:TO-263-5_TabPin3")
    SC.connect_power(sch, "U1.1", "+12V")
    SC.label_pin(sch, "U1.2", "SW")
    SC.connect_power(sch, "U1.3", "GND")
    SC.connect_power(sch, "U1.4", "+5V")
    SC.connect_power(sch, "U1.5", "GND")
    A(sch, "Device:L", 150, 40, ref="L1", value="33u", footprint="Inductor_SMD:L_Bourns_SRR1260")
    SC.label_pin(sch, "L1.1", "SW")
    SC.connect_power(sch, "L1.2", "+5V")
    A(sch, "Device:D_Schottky", 150, 90, ref="D1", value="SS34", footprint="Diode_SMD:D_SMA")
    SC.label_pin(sch, "D1.1", "SW")
    SC.connect_power(sch, "D1.2", "GND")
    A(sch, "Device:C_Polarized", 180, 90, ref="C2", value=c2, footprint="Capacitor_THT:CP_Radial_D10.0mm_P5.00mm")
    SC.connect_power(sch, "C2.2" if c2_flipped else "C2.1", "+5V")
    SC.connect_power(sch, "C2.1" if c2_flipped else "C2.2", "GND")
    A(sch, "Regulator_Linear:AMS1117-3.3", 220, 50, ref="U2", value="AMS1117-3.3",
      footprint="Package_TO_SOT_SMD:SOT-223-3_TabPin2")
    SC.connect_power(sch, "U2.3", "+5V")
    SC.connect_power(sch, "U2.2", "+3V3")
    SC.connect_power(sch, "U2.1", "GND")
    A(sch, "Device:C", 260, 90, ref="C3", value="10u 10V", footprint="Capacitor_SMD:C_0805_2012Metric")
    SC.connect_power(sch, "C3.1", "+3V3")
    SC.connect_power(sch, "C3.2", "GND")
    return sch


def _intent(c):
    """Everything the formulas need, spelled out (so the table's values do not hide a formula bug)."""
    return {"rails": RAILS, "sources": ["VRAW"], "loads": {"+5V": c["i5"], "+3V3": c["i3"]},
            "parts": {"U1": {"i_max": 3.0, "fsw": c["fsw"], "eff": c["eff"], "vdo": 1.5},
                      "U2": {"i_max": 1.0, "vdo": 1.3, "iq": c["iq"], "theta_ja": c["th"], "tj_max": 125},
                      "D1": {"if_avg": c["if_avg"], "vrrm": 40, "vf": c["vf"]},
                      "L1": {"isat": c["isat"], "irms": c["irms"]},
                      "C1": {"ripple_a": c["rip_in"]}, "C2": {"ripple_a": c["rip_out"]},
                      "F1": {"ihold": c["ihold"]}},
            **({"derating": c["derating"]} if c.get("derating") else {})}


def _gen(rng):
    return {"i5": rng.choice([0.0, 0.05, 0.3, 1.0]), "i3": rng.choice([0.0, 0.02, 0.15, 0.4]),
            "fsw": rng.choice([52e3, 150e3]), "eff": rng.choice([0.7, 0.8, 0.9]), "iq": rng.choice([0.0, 0.005, 0.01]),
            "th": rng.choice([60.0, 90.0, 140.0]), "if_avg": rng.choice([1.0, 3.0]), "vf": rng.choice([0.3, 0.55]),
            "isat": rng.choice([1.0, 3.0, 6.0]), "irms": rng.choice([1.0, 3.0]), "rip_in": rng.choice([0.2, 1.0]),
            "rip_out": rng.choice([0.1, 0.5]), "ihold": rng.choice([0.5, 2.0]),
            "derating": {k: rng.choice([0.5, 0.8, 1.0]) for k in rng.sample(
                ["semi_current", "semi_voltage", "inductor_current", "fuse_hold", "cap_ripple"], 3)}
            | {"tj_margin_c": rng.choice([10.0, 25.0, 40.0])}}


def _hand(c):
    """Every stress value by hand: {(check, part): value}."""
    D = {"semi_current": 0.8, "semi_voltage": 0.8, "inductor_current": 0.8, "fuse_hold": 0.8, "cap_ripple": 0.8,
         "tj_margin_c": 25.0, **c.get("derating", {})}
    vin, v5, v3 = RAILS["+12V"], RAILS["+5V"], RAILS["+3V3"]
    io2 = c["i3"]
    io1 = c["i5"] + io2 + c["iq"]
    iin1 = v5["nom"] * io1 / (c["eff"] * vin["min"])
    dmin = (v5["nom"] + c["vf"]) / (vin["max"] + c["vf"])
    dmax = (v5["nom"] + c["vf"]) / (vin["min"] + c["vf"])
    di = (vin["max"] - v5["nom"]) * dmin / (L1_H * (1 - L_TOL) * c["fsw"])
    dw = min(max(0.5, dmin), dmax)
    v = {("reg_current", "U1"): (io1, 3.0 * D["semi_current"]),
         ("reg_current", "U2"): (io2, 1.0 * D["semi_current"]),
         ("ldo_dropout", "U2"): (v5["min"] - v3["max"], 1.3),
         ("buck_headroom", "U1"): (vin["min"] - v5["max"], 1.5),
         ("linear_heat", "U2"): (TA + ((v5["max"] - v3["min"]) * io2 + v5["max"] * c["iq"]) * c["th"],
                                 125 - D["tj_margin_c"]),
         ("inductor_peak", "L1"): (io1 + di / 2, c["isat"] * D["inductor_current"]),
         ("inductor_rms", "L1"): (math.sqrt(io1 ** 2 + di ** 2 / 12), c["irms"] * D["inductor_current"]),
         ("diode_current", "D1"): (io1 * (1 - dmin), c["if_avg"] * D["semi_current"]),
         ("diode_voltage", "D1"): (vin["max"], 40 * D["semi_voltage"]),
         ("cout_ripple", "U1"): (di / math.sqrt(12), c["rip_out"] * D["cap_ripple"]),
         ("cin_ripple", "U1"): (io1 * math.sqrt(dw * (1 - dw)), c["rip_in"] * D["cap_ripple"]),
         ("link_current", "F1"): (iin1, c["ihold"] * D["fuse_hold"]),
         ("tvs_standoff", "D2"): (vin["max"], 16.0)}
    return v


def _by(out):
    return {(f["check"], f["part"]): f for f in out["findings"]}


def _ap(a, b, rel=1e-6):
    return math.isclose(a, b, rel_tol=rel, abs_tol=1e-9)


def test_every_number_is_the_hand_formula(work):
    """Each power-path stress value and its limit equal the hand calculation over random loads,
    ratings and efficiencies, and ok is value against limit.
    Catches: the LDO's input current left off the buck's load, buck input current at nominal Vin,
    the inductor tolerance or the diode drop left out of D / ΔI, the ripple duty taken at the wrong
    end, the fuse charged with the downstream rail's current instead of the buck's input, a
    derating applied twice or not at all, ok judged the wrong way round on dropout / headroom."""
    chain = _chain(work)
    S = _S()

    def holds(c, out):
        got = _by(out)
        for key, (val, lim) in _hand(c).items():
            assert key in got, f"no {key} finding; have {sorted(got)}"
            f = got[key]
            assert math.isclose(f["value"], val, rel_tol=2e-5, abs_tol=1e-9), (key, f, val)
            assert math.isclose(f["limit"], lim, rel_tol=2e-5, abs_tol=1e-9), (key, f, lim)
            ge = key[0] in ("ldo_dropout", "buck_headroom")
            assert f["ok"] == (val >= lim - 1e-9 if ge else val <= lim + 1e-9), (key, f)

    P.postcondition(lambda c: S.check_stress(chain, _intent(c)), _gen, holds, seeds=range(8))


def test_each_overstress_is_caught_and_named(work):
    """Inside its ratings the chain passes; each mistake makes it fail, naming the part at fault.
    Catches: a check that is computed but never fails, passed not following the findings, a
    failure that does not say which part."""
    chain = _chain(work)
    S = _S()
    safe = {"i5": 0.2, "i3": 0.1, "fsw": 150e3, "eff": 0.8, "iq": 0.005, "th": 60.0, "if_avg": 3.0, "vf": 0.5,
            "isat": 6.0, "irms": 5.0, "rip_in": 2.0, "rip_out": 2.0, "ihold": 2.0}
    mistakes = [("i3", 0.9, "U2"),        # LDO cooks: 40 + (1.8·0.9 + 0.026)·60 ≈ 139 °C
                ("isat", 0.5, "L1"), ("irms", 0.3, "L1"), ("if_avg", 0.2, "D1"),
                ("rip_out", 0.05, "U1"), ("rip_in", 0.05, "U1"), ("ihold", 0.1, "F1"),
                ("i5", 2.8, "U1")]

    def gen(rng):
        return {"case": dict(safe), "mistake": rng.choice(mistakes)}

    def check(x):
        out = S.check_stress(chain, _intent(x["case"]))
        bad = [f"{f['check']} {f['part']}" for f in out["findings"] if not f["ok"]] + \
              [f"{n['check']} {n['part']}" for n in out["needs"] if n["power_path"]]
        assert out["passed"], "; ".join(bad)

    def break_it(x):
        k, v, _ = x["mistake"]
        x["case"][k] = v

    P.catches(check, gen, break_it=break_it, named=lambda x: [x["mistake"][2]], seeds=range(8))


def test_unknown_power_path_rating_fails_unless_waived(work):
    """A power-path part with no rating fails the check (it is not quietly passed); waiving it with a
    reason removes the failure and lists the waiver. Off-path parts with no rating only warn.
    Catches: unknown ratings treated as fine, a waiver ignored, a waiver that hides other parts."""
    chain = _chain(work, fuse="MF-MSMF200/16")      # a part number: "2A" would be its rating
    S = _S()
    base = {"i5": 0.2, "i3": 0.1, "fsw": 150e3, "eff": 0.8, "iq": 0.005, "th": 60.0, "if_avg": 3.0, "vf": 0.5,
            "isat": 6.0, "irms": 5.0, "rip_in": 2.0, "rip_out": 2.0, "ihold": 2.0}

    def check(x):
        ref, key = x
        it = _intent(base)
        it["parts"][ref].pop(key)
        out = S.check_stress(chain, it)
        assert not out["passed"], f"{ref}.{key} unknown but passed"
        assert any(n["power_path"] and (n["part"] == ref or ref in n["why"]) for n in out["needs"]), out["needs"]
        it["parts"][ref] = {"waive": "rated by bench test"}
        if ref == "C2":  # the ripple check belongs to the regulator: waive that instead
            it["parts"]["U1"]["waive"] = "ripple measured"
        out = S.check_stress(chain, it)
        assert ref in out["waived"] or "U1" in out["waived"], out["waived"]
        assert not [n for n in out["needs"] if n["power_path"] and n["part"] in (ref, "U1")], out["needs"]
        others = [f for f in out["findings"] if f["part"] == "U2"]
        assert others, "waiving one part hid the others"

    for x in (("L1", "isat"), ("L1", "irms"), ("F1", "ihold"), ("C2", "ripple_a")):
        check(x)


def test_a_board_with_nothing_to_rate_is_not_checked(work):
    """Sixty of 109 foreign boards came here with no rating and no rail of known voltage: 'passed' for them said that parts had been
    held against ratings. Catches: a pass, or a failure, with no finding behind it, from the stress check and the heat check alike."""
    from kicad_mcp.explore.layout_checks import check_part_heat
    sch = _new(work, "bare")
    SC.add_symbol(sch, "Connector_Generic:Conn_01x02", 60, 60, ref="J1")
    for out in (_S().check_stress(sch, {}), check_part_heat(sch, {})):
        assert out["status"] == "not checked" and out["passed"] is None and out["why"], out


def test_a_rail_with_no_load_fails(work):
    """A regulator's rail with no loads entry fails (a missing load is not 0 A); writing 0 passes it.
    Catches: a forgotten load making every current 0 and every check pass."""
    chain = _chain(work)
    S = _S()
    c = {"i5": 0.2, "i3": 0.1, "fsw": 150e3, "eff": 0.8, "iq": 0.005, "th": 60.0, "if_avg": 3.0, "vf": 0.5,
         "isat": 6.0, "irms": 5.0, "rip_in": 2.0, "rip_out": 2.0, "ihold": 2.0}
    it = _intent(c)
    del it["loads"]["+3V3"]
    out = S.check_stress(chain, it)
    assert any(n["check"] == "loads" and n["part"] == "+3V3" and n["power_path"] for n in out["needs"]), out["needs"]
    assert not out["passed"]
    it["loads"]["+3V3"] = 0
    out = S.check_stress(chain, it)
    assert not any(n["check"] == "loads" for n in out["needs"]), out["needs"]


def test_power_budget_balances(work):
    """At nominal voltages, power in = power to the loads + regulator losses, for random loads.
    Catches: a regulator's input counted twice or not at all, a load counted on two rails, the
    budget mixing Vin min and nominal."""
    chain = _chain(work)
    S = _S()

    def holds(c, out):
        p = out["power"]
        assert "error" not in p, p
        want_out = 5 * c["i5"] + 3.3 * c["i3"]
        assert math.isclose(p["p_out_w"], want_out, rel_tol=1e-5, abs_tol=1e-9), (p, want_out)
        assert math.isclose(p["p_in_w"], p["p_out_w"] + p["losses_w"], rel_tol=1e-4, abs_tol=1e-9), p
        io1 = c["i5"] + c["i3"] + c["iq"]
        assert math.isclose(p["p_in_w"], 5 * io1 / c["eff"], rel_tol=1e-4, abs_tol=1e-9), p

    P.postcondition(lambda c: S.check_stress(chain, _intent(c)), _gen, holds, seeds=range(5))


def test_tighter_derating_never_passes_a_failure(work):
    """Tightening any derating fraction keeps every failure a failure.
    Catches: a fraction applied upside down (rating / f), a key read from the wrong name."""
    chain = _chain(work)
    S = _S()
    keys = ["semi_current", "semi_voltage", "inductor_current", "fuse_hold", "cap_ripple", "resistor_power",
            "cap_voltage_electrolytic", "cap_voltage_ceramic"]

    def gen(rng):
        c = _gen(rng)
        k = rng.choice(keys)
        a, b = sorted(rng.sample([0.3, 0.5, 0.7, 0.9, 1.0], 2))
        return {"c": c, "k": k, "tight": a, "loose": b}

    def check(x):
        fails = []
        for f in (x["loose"], x["tight"]):
            out = S.check_stress(chain, _intent({**x["c"], "derating": {x["k"]: f}}))
            fails.append({(g["check"], g["part"]) for g in out["findings"] if not g["ok"]})
        assert fails[0] <= fails[1], f"{x['k']} tightened {x['loose']} -> {x['tight']} passed {fails[0] - fails[1]}"

    P.for_all(gen, check, seeds=range(6))


def test_caps_judged_at_rail_max_and_by_polarity(work):
    """A 16 V electrolytic on +12V passes at the nominal 12 V (75 % of 16 V, under the 0.8 limit)
    but must fail at the rail's 14 V maximum; a reversed electrolytic fails cap_polarity; the
    right way round passes it.
    Catches: caps judged at nominal rails, polarity never looked at, + and − pins swapped."""
    S = _S()
    flat = {**RAILS, "+5V": {"nom": 5, "min": 4.8, "max": 5.2}}
    c = {"i5": 0.2, "i3": 0.1, "fsw": 150e3, "eff": 0.8, "iq": 0.005, "th": 60.0, "if_avg": 3.0, "vf": 0.5,
         "isat": 6.0, "irms": 5.0, "rip_in": 2.0, "rip_out": 2.0, "ihold": 2.0}
    sch = _chain(work)
    # C1 is '100u 25V' on +12V; give it a 16 V rating through the intent
    it = {**_intent(c), "rails": flat}
    it["parts"]["C1"]["v_max"] = 16
    got = _by(S.check_stress(sch, it))[("cap_voltage", "C1")]
    assert math.isclose(got["value"], 14.0, rel_tol=1e-4) and not got["ok"], got
    it["rails"] = {**flat, "+12V": {"nom": 12, "min": 10, "max": 12.5}}
    got = _by(S.check_stress(sch, it))[("cap_voltage", "C1")]
    assert got["ok"], got
    assert _by(S.check_stress(sch, _intent(c)))[("cap_polarity", "C2")]["ok"]
    flipped = _chain(work, c2_flipped=True)
    got = _by(S.check_stress(flipped, _intent(c)))[("cap_polarity", "C2")]
    assert not got["ok"] and math.isclose(got["value"], -5.2, rel_tol=1e-3), got


def test_tvs_standoff_and_table_values(work):
    """A TVS whose standoff is under the rail's maximum fails; ratings with no intent come from the
    datasheet table by Value (SS34: 3 A, 40 V; SMBJ16A: 16 V standoff; LM2596: 3 A, 150 kHz) and
    say so in src.
    Catches: a TVS that conducts at the working voltage passing, the SSxy digits read the wrong way."""
    S = _S()
    c = {"i5": 0.2, "i3": 0.1, "fsw": 150e3, "eff": 0.8, "iq": 0.005, "th": 60.0, "if_avg": 3.0, "vf": 0.5,
         "isat": 6.0, "irms": 5.0, "rip_in": 2.0, "rip_out": 2.0, "ihold": 2.0}
    low = _chain(work, tvs="SMBJ12A")
    got = _by(S.check_stress(low, _intent(c)))[("tvs_standoff", "D2")]
    assert got["limit"] == 12.0 and not got["ok"], got
    sch = _chain(work)
    it = _intent(c)
    it["parts"]["D1"] = {}
    it["parts"]["U1"] = {}
    out = _by(S.check_stress(sch, it))
    assert _ap(out[("diode_voltage", "D1")]["limit"], 40 * 0.8) and "table" in out[("diode_voltage", "D1")]["src"]
    assert _ap(out[("diode_current", "D1")]["limit"], 3 * 0.8)
    assert _ap(out[("reg_current", "U1")]["limit"], 3 * 0.8) and "table" in out[("reg_current", "U1")]["src"]
    assert out[("tvs_standoff", "D2")]["limit"] == 16.0 and out[("tvs_standoff", "D2")]["ok"]


def test_series_fet_gate_clamped_by_zener(work):
    """A reverse-polarity P-FET: Vgs is the rail maximum, or the gate zener's Vz max when that is
    lower (BZT52C10: 10 V +5 % = 10.5 V); judged against vgs_max·semi_voltage.
    Catches: the clamp ignored, the clamp taken at nominal Vz, Vds not checked at the rail max."""
    S = _S()

    def build(zener):
        sch = _new(work, "fet")
        SC.add_symbol(sch, "Transistor_FET:AO3401A", 60, 50, ref="Q1", value="AO3401A",
                      footprint="Package_TO_SOT_SMD:SOT-23")
        SC.label_pin(sch, "Q1.3", "VRAW")
        SC.connect_power(sch, "Q1.2", "+12V")
        SC.label_pin(sch, "Q1.1", "GATE")
        SC.add_symbol(sch, "Device:R", 60, 100, ref="R1", value="100k", footprint="Resistor_SMD:R_0603_1608Metric")
        SC.label_pin(sch, "R1.1", "GATE")
        SC.connect_power(sch, "R1.2", "GND")
        if zener:
            SC.add_symbol(sch, "Device:D_Zener", 100, 80, ref="DZ1", value=zener, footprint="Diode_SMD:D_SOD-123")
            SC.connect_power(sch, "DZ1.1", "+12V")
            SC.label_pin(sch, "DZ1.2", "GATE")
        return sch

    it = {"rails": {"+12V": {"nom": 12, "min": 10, "max": 14}}, "sources": ["VRAW"], "loads": {"+12V": 0.5}}
    out = _by(S.check_stress(build("BZT52C10"), it))
    g = out[("fet_vgs", "Q1")]
    assert _ap(g["value"], 10.5) and _ap(g["limit"], 12 * 0.8) and not g["ok"], g
    assert _ap(out[("fet_vds", "Q1")]["value"], 14.0)
    assert _ap(out[("link_current", "Q1")]["value"], 0.5)
    g = _by(S.check_stress(build("BZT52C8V2"), it))[("fet_vgs", "Q1")]
    assert _ap(g["value"], 8.2 * 1.05) and g["ok"], g
    g = _by(S.check_stress(build(None), it))[("fet_vgs", "Q1")]
    assert _ap(g["value"], 14.0) and not g["ok"], g


def test_a_series_diode_carries_the_rail_and_a_clamp_diode_does_not(work):
    """A diode from the input to a supply net (reverse protection, OR-ing) is a series link and
    carries the load's current. A clamp diode from a signal (SCL) to that supply is not: it would
    put SCL in the power tree. The supply net here has no voltage in its name and also carries
    chip inputs strapped high (A0..A2), so it is told from a signal by its power pins.
    Catches: every diode taken as a link, no diode taken as one, power pins not looked at."""
    sch = _new(work, "dio")
    SC.add_symbol(sch, "Device:D", 40, 50, ref="D1", value="SS14", footprint="Diode_SMD:D_SMA")
    SC.label_pin(sch, "D1.2", "VRAW")            # A
    SC.label_pin(sch, "D1.1", "VSYS_D")          # K
    SC.add_symbol(sch, "Sensor_Temperature:LM75B", 100, 50, ref="U1", value="LM75B",
                  footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    SC.label_pin(sch, "U1.8", "VSYS_D")
    SC.connect_power(sch, "U1.4", "GND")
    for p in ("5", "6", "7"):
        SC.label_pin(sch, f"U1.{p}", "VSYS_D")
    SC.label_pin(sch, "U1.1", "SDA")
    SC.label_pin(sch, "U1.2", "SCL")
    SC.label_pin(sch, "U1.3", "ALERT_N")
    SC.add_symbol(sch, "Device:D", 160, 50, ref="D2", value="BAT54", footprint="Diode_SMD:D_SOD-323")
    SC.label_pin(sch, "D2.2", "SCL")             # A on the line, K on the supply
    SC.label_pin(sch, "D2.1", "VSYS_D")
    out = _by(_S().check_stress(sch, {"sources": ["VRAW"], "loads": {"VSYS_D": 0.2}}))
    assert ("link_current", "D1") in out and _ap(out[("link_current", "D1")]["value"], 0.2), sorted(out)
    assert not any(k[1] == "D2" and k[0].startswith("link") for k in out), sorted(out)


def test_a_small_series_resistor_carries_the_rail_and_its_heat_is_checked(work):
    """A sub-ohm resistor between two supplies (a current-limit or damping resistor after a fuse)
    carries the load's current, so the rail beyond it still has a source, and I² · R is held to the
    package's rating. A 10 kΩ pull-up from a signal to the same supply is no link.
    Catches: the rail beyond the resistor left with no supply, the resistor's heat never judged,
    every resistor taken as a link."""
    sch = _new(work, "res")
    SC.add_symbol(sch, "Device:R", 40, 50, ref="R1", value="0.47", footprint="Resistor_SMD:R_0805_2012Metric")
    SC.label_pin(sch, "R1.1", "VRAW")
    SC.label_pin(sch, "R1.2", "VSYS_R")
    SC.add_symbol(sch, "Sensor_Temperature:LM75B", 100, 50, ref="U1", value="LM75B",
                  footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    SC.label_pin(sch, "U1.8", "VSYS_R")
    SC.connect_power(sch, "U1.4", "GND")
    for p in ("5", "6", "7"):
        SC.label_pin(sch, f"U1.{p}", "VSYS_R")
    SC.label_pin(sch, "U1.1", "SDA")
    SC.label_pin(sch, "U1.2", "SCL")
    SC.label_pin(sch, "U1.3", "ALERT_N")
    SC.add_symbol(sch, "Device:R", 160, 50, ref="R2", value="10k", footprint="Resistor_SMD:R_0603_1608Metric")
    SC.label_pin(sch, "R2.1", "SCL")
    SC.label_pin(sch, "R2.2", "VSYS_R")
    S = _S()
    out = _by(S.check_stress(sch, {"sources": ["VRAW"], "loads": {"VSYS_R": 0.2}}))
    g = out[("link_current", "R1")] if ("link_current", "R1") in out else None
    heat = out[("link_heat", "R1")]
    assert _ap(heat["value"], 0.2 ** 2 * 0.47) and heat["ok"], heat
    assert not any(k[1] == "R2" and k[0].startswith("link") for k in out), sorted(out)
    assert g is None or _ap(g["value"], 0.2), g
    hot = _by(S.check_stress(sch, {"sources": ["VRAW"], "loads": {"VSYS_R": 0.8}}))[("link_heat", "R1")]
    assert _ap(hot["value"], 0.8 ** 2 * 0.47) and not hot["ok"], hot
    # both its ends given as rails with a wide range: they move together, so it is judged by its current alone. Mistake
    # caught: a battery's 10 milliohm shunt said to burn 14 kW, one end at the battery's lowest voltage, one at its highest
    wide = {"nom": 16.8, "min": 13.2, "max": 25.2}
    out = _by(S.check_stress(sch, {"sources": ["VRAW"], "rails": {"VRAW": wide, "VSYS_R": wide}, "loads": {"VSYS_R": 0.2}}))
    assert out[("link_heat", "R1")]["ok"] and ("resistor_power", "R1") not in out, sorted(out)


def test_bad_stress_intent_is_refused(work):
    """Misspelt or impossible stress intent raises instead of being ignored.
    Catches: a typo (i_sat for isat) silently dropping a rating, a derating above 1, a negative load."""
    chain = _chain(work)
    S = _S()
    bad = [{"parts": {"L1": {"i_sat": 3}}}, {"derating": {"semi_current": 1.5}}, {"derating": {"bogus": 0.5}},
           {"loads": {"+5V": -1}}, {"loads": {"NOPE": 1}}, {"parts": {"U1": {"kind": "boost"}}},
           {"parts": {"U1": {"eff": 1.5}}}, {"parts": {"U1": {"waive": ""}}}, {"sources": "VRAW"}]

    def gen(rng):
        return rng.choice(bad)

    def check(x):
        try:
            S.check_stress(chain, {"rails": RAILS, **x})
        except ALLOWED:
            return
        raise AssertionError(f"accepted {x}")

    P.for_all(gen, check, seeds=range(12))


def test_check_board_has_a_stress_section_that_owns_ratings(work):
    """check_board runs stress as its own section, failing on an overloaded part by name, and the
    voltages section no longer judges cap voltage or resistor power (one verdict per part).
    Catches: the section not wired in, its failures not reaching check_board, double verdicts."""
    chain = _chain(work)
    from kicad_mcp.checks.design_check import check_board
    c = {"i5": 0.2, "i3": 0.9, "fsw": 150e3, "eff": 0.8, "iq": 0.005, "th": 60.0, "if_avg": 3.0, "vf": 0.5,
         "isat": 6.0, "irms": 5.0, "rip_in": 2.0, "rip_out": 2.0, "ihold": 2.0}
    it = _intent(c)
    it["parts"]["C1"]["v_max"] = 13  # 14 V max on a 13 V cap: a cap_voltage failure for stress, not voltages
    res = check_board(chain, it, skip=["erc", "design", "worst_case", "drawing", "pcb"])
    st = res["sections"]["stress"]
    assert not st["passed"] and any("U2" in f and "linear_heat" in f for f in st["failures"]), st["failures"]
    assert any("cap_voltage: C1" in f for f in st["failures"]), st["failures"]
    v = res["sections"]["voltages"]
    assert not any("cap_voltage" in f or "resistor_power" in f for f in v["failures"] + v["warnings"]), v


def test_passives_the_simulation_cant_reach_are_named_not_skipped(work):
    """A resistor and a capacitor on a net set from off the board (a connector pin) have no DC
    voltage: each is a need naming that net, never left out of the result. Catches: a part silently missing from both findings and needs."""
    S = _S()
    sch = _new(work, "dark")
    SC.add_symbol(sch, "Device:R", 60, 60, ref="R1", value="10k", footprint="Resistor_SMD:R_0603_1608Metric")
    SC.add_symbol(sch, "Device:C", 90, 60, ref="C1", value="100n 16V", footprint="Capacitor_SMD:C_0603_1608Metric")
    SC.add_symbol(sch, "Device:R", 120, 60, ref="R2", value="1k", footprint="Resistor_SMD:R_0603_1608Metric")
    SC.add_symbol(sch, "Connector_Generic:Conn_01x01", 150, 60, ref="J1", value="IN",
                  footprint="Connector_PinHeader_2.54mm:PinHeader_1x01_P2.54mm_Vertical")
    SC.connect_power(sch, "R1.1", "+5V")
    for pin in ("R1.2", "C1.1", "J1.1"):
        SC.label_pin(sch, pin, "EXT")
    SC.connect_power(sch, "C1.2", "GND")
    SC.connect_power(sch, "R2.1", "+5V")
    SC.connect_power(sch, "R2.2", "GND")
    out = S.check_stress(sch, {"rails": {"+5V": {"nom": 5, "min": 4.75, "max": 5.25}}})
    needs = {(n["check"], n["part"]): n["why"] for n in out["needs"]}
    assert "EXT" in needs.get(("cap_voltage", "C1"), "") and "EXT" in needs.get(("resistor_power", "R1"), ""), out
    got = _by(out)[("resistor_power", "R2")]
    assert math.isclose(got["value"], 5.25 ** 2 / 1000, rel_tol=1e-3), got


def test_a_buck_whose_switch_pin_is_named_ph_is_checked(work):
    """Catches: a regulator was only found by an OUT pin, so a buck whose switch pin is named PH
    (TI TPS5430/TPS5450) or SW/LX with no OUT pin was skipped: its inductor, catch diode and input
    current went unchecked and the power budget showed no loss and no input current at all."""
    sch = _new(work, "ph")
    A = SC.add_symbol
    A(sch, "Regulator_Switching:TPS5430DDA", 110, 50, ref="U1", value="TPS5430")
    SC.connect_power(sch, "U1.7", "+12V")
    SC.label_pin(sch, "U1.8", "PH")
    SC.connect_power(sch, "U1.6", "GND")
    SC.connect_power(sch, "U1.9", "GND")
    A(sch, "Device:L", 150, 40, ref="L1", value="33u", footprint="Inductor_SMD:L_Bourns_SRR1260")
    SC.label_pin(sch, "L1.1", "PH")
    SC.connect_power(sch, "L1.2", "+5V")
    A(sch, "Device:D_Schottky", 150, 90, ref="D1", value="SS34", footprint="Diode_SMD:D_SMA")
    SC.label_pin(sch, "D1.1", "PH")
    SC.connect_power(sch, "D1.2", "GND")
    it = {"rails": {"+12V": RAILS["+12V"], "+5V": RAILS["+5V"]}, "sources": ["+12V"], "loads": {"+5V": 2.0},
          "parts": {"U1": {"kind": "buck", "i_max": 3.0, "fsw": 500e3, "eff": 0.8, "vdo": 1.5},
                    "D1": {"if_avg": 3.0, "vrrm": 40, "vf": 0.5}, "L1": {"isat": 6.0, "irms": 5.0}}}
    out = _S().check_stress(sch, it)
    by = _by(out)
    assert ("reg_current", "U1") in by and _ap(by[("reg_current", "U1")]["value"], 2.0), out["findings"]
    assert ("inductor_peak", "L1") in by and ("diode_current", "D1") in by, out["findings"]
    p = out["power"]
    assert _ap(p["p_in_w"], 5 * 2.0 / 0.8, 1e-4), p
    assert _ap(p["losses_w"], 5 * 2.0 * (1 / 0.8 - 1), 1e-4), p


def _discrete_buck(work, series=False):
    """+12V -> P-FET Q1 (source on the rail, gate pulled up) -> SW -> L1 -> +5V, catch diode D1 up
    from ground. series=True leaves out the inductor and diode: the FET is a plain load switch."""
    sch = _new(work, "dbuck")
    A = SC.add_symbol
    A(sch, "Transistor_FET:AO3401A", 100, 60, ref="Q1", value="AO3401A")
    A(sch, "Device:R", 80, 40, ref="R1", value="10k", footprint="Resistor_SMD:R_0603_1608Metric")
    SC.connect_power(sch, "Q1.2", "+12V")      # AO3401A: 1 G, 2 S, 3 D
    SC.connect_power(sch, "R1.1", "+12V")
    SC.label_pin(sch, "R1.2", "G")
    SC.label_pin(sch, "Q1.1", "G")
    if series:
        SC.connect_power(sch, "Q1.3", "+5V")
        return sch
    SC.label_pin(sch, "Q1.3", "SW")
    A(sch, "Device:L", 150, 40, ref="L1", value="22u", footprint="Inductor_SMD:L_12x12mm_H8mm")
    SC.label_pin(sch, "L1.1", "SW")
    SC.connect_power(sch, "L1.2", "+5V")
    A(sch, "Device:D_Schottky", 150, 90, ref="D1", value="SS34", footprint="Diode_SMD:D_SMA")
    SC.label_pin(sch, "D1.1", "SW")
    SC.connect_power(sch, "D1.2", "GND")
    return sch


def test_a_buck_built_from_a_fet_is_a_converter_not_a_series_link(work):
    """Catches: a buck with no regulator IC (a P-FET switch, inductor and catch diode, driven by a
    comparator) read as a series FET carrying +12V straight to +5V: the whole 2 A load as DC heat in
    the FET, Vgs taken as the full rail even with the drive stated, the inductor and diode never
    checked, and the power budget putting +5V at 12 V. Found on the discrete buck converter. The
    FET's ref stands for the converter: kind / fsw / eff / vgs_drive come from its parts entry, and
    every number is the hand formula."""
    sch = _discrete_buck(work)
    fsw, eff, L = 200e3, 0.85, 22e-6
    it = {"rails": {"+12V": RAILS["+12V"], "+5V": RAILS["+5V"]}, "sources": ["+12V"], "loads": {"+5V": 2.0},
          "parts": {"Q1": {"fsw": fsw, "eff": eff, "vgs_drive": 8.6},
                    "D1": {"if_avg": 3.0, "vrrm": 40, "vf": 0.5}, "L1": {"isat": 3.6, "irms": 3.6}}}
    out = _S().check_stress(sch, it)
    by = _by(out)
    assert not any(k[0] == "link_current" and k[1] == "Q1" for k in by), out["findings"]
    vmin, vmax, vout = RAILS["+12V"]["min"], RAILS["+12V"]["max"], RAILS["+5V"]["nom"]
    dmin, dmax = (vout + 0.5) / (vmax + 0.5), (vout + 0.5) / (vmin + 0.5)
    di = (vmax - vout) * dmin / (L * 0.8 * fsw)
    D = _S().DERATING
    assert _ap(by[("inductor_peak", "L1")]["value"], 2.0 + di / 2, 1e-4), by[("inductor_peak", "L1")]
    assert _ap(by[("switch_current", "Q1")]["value"], 2.0 + di / 2, 1e-4), by[("switch_current", "Q1")]
    assert _ap(by[("switch_current", "Q1")]["limit"], 4.0 * D["semi_current"], 1e-6)       # AO3401A table
    assert _ap(by[("diode_current", "D1")]["value"], 2.0 * (1 - dmin), 1e-4)
    assert _ap(by[("fet_vds", "Q1")]["value"], vmax + 0.5, 1e-6)
    assert _ap(by[("fet_vgs", "Q1")]["value"], 8.6, 1e-6) and by[("fet_vgs", "Q1")]["ok"]
    heat = by[("switch_heat", "Q1")]
    assert _ap(heat["value"], 40 + 2.0 ** 2 * dmax * 0.085 * 250, 1e-4), heat
    p = out["power"]
    assert _ap(p["rails"]["+5V"]["v"], vout) and _ap(p["p_in_w"], vout * 2.0 / eff, 1e-4), p
    # no drive stated: the full rail (14 V) is the gate's worst case, over AO3401A's 12 V · 0.8
    it["parts"]["Q1"].pop("vgs_drive")
    by2 = _by(_S().check_stress(sch, it))
    assert _ap(by2[("fet_vgs", "Q1")]["value"], vmax) and not by2[("fet_vgs", "Q1")]["ok"]


def test_a_fet_with_no_inductor_stays_a_series_link(work):
    """The converter needs the inductor and the catch diode on the FET's far side: a P-FET load switch
    from +12V to +5V must still be checked as a series link carrying the load current."""
    sch = _discrete_buck(work, series=True)
    it = {"rails": {"+12V": RAILS["+12V"], "+5V": RAILS["+5V"]}, "sources": ["+12V"], "loads": {"+5V": 0.5}}
    by = _by(_S().check_stress(sch, it))
    assert ("link_current", "Q1") in by and _ap(by[("link_current", "Q1")]["value"], 0.5), by
    assert ("switch_current", "Q1") not in by


def test_a_passive_the_dc_run_cannot_solve_is_named_not_skipped(work):
    """Catches: a pull-up on a comparator's open-collector output dropped from resistor_power, and a
    cap on the comparator's input from cap_voltage, without a word, because no DC run can put a
    voltage on their nets.
    On the discrete buck the gate-drive pull-up there dissipates most of its 0603 rating while the FET
    is off, and the report said nothing about it. Those parts now come back as one non-blocking need
    per check, naming each one; a resistor between two solved rails is still measured as before."""
    from kicad_mcp.design import netlist_design as ND
    t = ("U1 Comparator:LM393 LM393 SOIC8\nU2 Reference_Voltage:TL432DBZ CJ431 SOT23\n"
         "R1 R 2.7k 0603\nR2 R 3.3k 0603\nR3 R 1k 0603\nC1 C \"10n 50V\" 0603\n"
         "+12V: U1.V+ R1.1 R3.1\nGND: U1.V- U2.A C1.2\nREF: R1.2 U2.REF U2.K U1.3 U1.5\n"
         "OUT: U1.1 R2.1\nFB: U1.2 U1.6 C1.1\n+5V: R2.2 R3.2\nNC: U1.7\n")
    sch = ND.design_from_netlist(str(work / "dark"), "d", t, pcb=False)["sch"]
    it = {"rails": {"+12V": RAILS["+12V"], "+5V": RAILS["+5V"]}, "sources": ["+12V"],
          "loads": {"+5V": 0.01, "+12V": 0}}
    out = _S().check_stress(sch, it)
    dark = {n["check"]: n for n in out["needs"] if "could not solve" in n["why"]}
    assert dark["resistor_power"]["part"] == "R2", out["needs"]     # the open-collector pull-up
    assert dark["cap_voltage"]["part"] == "C1", out["needs"]
    assert not any(n["power_path"] for n in dark.values())
    by = _by(out)
    # the reference has no model, so its bias resistor R1 is not solved either. Left out of the DC run, the CJ431
    # lets REF rise to 12 V and R1 seem to burn nothing; a TL431-type reference with K on REF holds VREF, 2.5 V, there
    # (TL431 data sheet), and R1 burns 9.5² / 2.7k = 33 mW
    assert ("resistor_power", "R1") not in by, out["findings"]
    assert "R1" in {n["part"] for n in out["needs"] if n["check"] == "resistor_power"}, out["needs"]
    r3 = by[("resistor_power", "R3")]
    _ap(r3["value"], (RAILS["+12V"]["max"] - RAILS["+5V"]["min"]) ** 2 / 1e3)


def test_a_capacitors_type_is_read_from_what_states_it():
    """Mistake caught: "elec" found inside "Dielectric" or "Samsung Electro-Mechanics", so a ceramic allowed 0.8 of its
    rating, not 0.5; a real electrolytic or tantalum no longer known by its symbol, footprint or value."""
    kind = lambda value="10u 16V", fp="", lib="Device:C", **fields: _S()._dielectric(  # noqa: E731
        {"value": value, "footprint": fp, "lib": lib, "fields": fields})
    chip = "Capacitor_SMD:C_0603_1608Metric"
    for code in ("X5R", "X7R", "C0G", "COG", "NP0", "Y5V"):
        for fp in ("", chip, "Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm"):
            assert kind(fp=fp, Dielectric=code) == "ceramic", (code, fp)
        assert kind(f"100nF/50V/{code}") == "ceramic", code
    assert kind(CapacitorType="Ceramic") == "ceramic"
    assert kind(Dielectric="X7R", Manufacturer="Tantalum Electrolytic Co") == "ceramic"
    for maker in ("Samsung Electro-Mechanics", "Tantronics Electronics", "Panasonic Electronic Components"):
        assert kind(fp=chip, Manufacturer=maker, Supplier=maker) == "ceramic", maker
        assert kind(Manufacturer=maker, Dielectric="") == "unknown", maker       # judged at the strictest limit
    alu = "Device:C_Polarized"
    for got in (kind(fp="Capacitor_THT:CP_Radial_D8.0mm_P3.50mm"), kind(fp="Capacitor_SMD:CP_Elec_6.3x7.7", lib=alu),
                kind(fp="My:C_Elec_6.3x7.7"), kind(fp="Capacitor_THT:CP_Axial_L18.0mm_D6.5mm_P25.00mm_Horizontal"),
                kind("100u 25V electrolytic"), kind(Type="Aluminum Electrolytic"), kind(Material="Aluminium", lib=alu)):
        assert got == "electrolytic", got
    # the loosest limit is earned: a polarised symbol, a library's nickname or a tantalum case size does not give it
    for got in (kind(lib=alu), kind(lib="Device:CP"), kind(lib="Device:C_Polarized_Small_US"), kind(lib="Samsung_Elec:CL10"),
                kind(lib=alu, fp="MyLib:CP_EIA-3216-18_Kemet-A"), kind(fp="Samsung_Elec:CL10"), kind(lib="CP:C_X"),
                kind(lib=alu, Description="Polarized capacitor, electrolytic tester"), kind(lib=alu, fp=chip)):
        assert got == "unknown", got
    for got in (kind(fp="Capacitor_Tantalum_SMD:CP_EIA-3216-18_Kemet-A", lib=alu, Type="Tantalum"),
                kind(fp="Capacitor_THT:CP_Radial_Tantal_D5.0mm_P2.50mm"), kind("10u 16V tantalum"),
                kind("10u/16V/Tant"), kind(Material="Tantalum", lib=alu), kind(lib=alu, Description="CAP TANT 10UF 10% 16V"),
                kind(lib=alu, CapacitorType="Tantalum"), kind(lib=alu, Category="Tantalum Capacitors")):
        assert got == "tantalum", got


def test_a_rail_behind_a_filter_resistor_keeps_its_voltage(work):
    """VPLL (at least 1.15 V) behind 100 ohm from +1V2 (at least 1.18 V): 0.2 mA leaves it 1.16 V, 5 mA leaves 0.68 V.
    The same current is part of what +1V2 is asked for. Catches: a supply's own filter dropping it out of its range with
    every check passing, because only a resistor under 1 ohm was taken for part of the supply."""
    sch = _new(work, "pll")
    SC.add_symbol(sch, "Device:R", 40, 50, ref="R1", value="100", footprint="Resistor_SMD:R_0402_1005Metric")
    SC.add_symbol(sch, "Device:C", 80, 50, ref="C1", value="4.7u", footprint="Capacitor_SMD:C_0402_1005Metric")
    SC.add_symbol(sch, "Connector_Generic:Conn_01x02", 120, 50, ref="J1", value="IN", footprint="Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical")
    for pin, net in (("R1.1", "V1V2"), ("J1.1", "V1V2"), ("R1.2", "VPLL"), ("C1.1", "VPLL")):
        SC.label_pin(sch, pin, net)
    for pin in ("C1.2", "J1.2"):
        SC.connect_power(sch, pin, "GND")
    rails = {"V1V2": {"nom": 1.2, "min": 1.18, "max": 1.24}, "VPLL": {"nom": 1.2, "min": 1.15, "max": 1.24}}
    for amps, ok in ((0.0002, True), (0.005, False)):
        f = _by(_S().check_stress(sch, {"sources": ["V1V2"], "rails": rails, "tolerance": {"R": 0}, "loads": {"VPLL": amps}}))[("link_drop", "R1")]
        assert _ap(f["value"], 1.18 - 100 * amps) and f["limit"] == 1.15 and f["ok"] is ok, f


def test_a_fuses_hold_current_is_read_from_its_value():
    """A fuse's value as schematics write it, in A or mA, with what stands round it: the first current is the one it holds.
    Without a unit nothing is made up. Catches: mA taken for A (a fuse a thousand times too strong), 24 V read as amps."""
    from types import SimpleNamespace as NS

    def gen(rng):
        ma = rng.choice([50, 200, 500, 750, 1100, 2000, 5000])
        amps = [f"{ma}mA", f"{ma} mA", f"{ma / 1000:g}A", f"{ma / 1000:g} A"]
        return rng.choice(["{}", "{} 24V", "24V {}", "polyfuse {}", "{}/3A trip", "fast {} 1206"]).format(rng.choice(amps)), ma / 1000

    def check(c):
        d, src = _S()._data(NS(parts={"F1": {"value": c[0], "lib": "Device:Fuse"}}, it={"parts": {}}), "F1")
        assert abs(d["ihold"] - c[1]) < 1e-9 and "value" in src["ihold"], (c, d)
    P.for_all(gen, check, seeds=range(60))
    for value in ("Fuse", "0.5", "24V", "MF-MSMF050"):
        assert "ihold" not in _S()._data(NS(parts={"F1": {"value": value, "lib": "Device:Fuse"}}, it={"parts": {}}), "F1")[0], value


def test_the_tables_ratings_are_the_datasheets_limits():
    """Each regulator's figures as its datasheet guarantees them over temperature: TI SNVS124 and SNVS107 (switch saturation at 3 A, lowest
    oscillator frequency), SLVS561 and SNOS412 (800 mA; dropout at 800 mA for the commercial and the I grade), ST LD1117 and AMS1117 (800 mA).
    Catches: a typical figure, or a neighbour's (TLV1117 at 1 A, LM2576 at 1.5 V) called a maximum."""
    from types import SimpleNamespace as NS
    for value, want in {"LM2596S-ADJ": {"i_max": 3.0, "vdo": 1.5, "fsw": 110e3}, "LM2576T-5": {"i_max": 3.0, "vdo": 2.0, "fsw": 42e3},
                        "TLV1117-33": {"i_max": 0.8, "vdo": 1.3}, "TLV1117IDCYR": {"i_max": 0.8, "vdo": 1.4}, "LM1117MP-3.3": {"i_max": 0.8, "vdo": 1.3},
                        "LM1117IMP-ADJ": {"i_max": 0.8, "vdo": 1.4}, "LD1117S33TR": {"i_max": 0.8, "vdo": 1.3}, "AMS1117-3.3": {"i_max": 0.8, "vdo": 1.3},
                        "LM317T": {"i_max": 1.5, "vdo": 3.0}}.items():
        d, src = _S()._data(NS(parts={"U1": {"value": value}}, it={"parts": {}}), "U1")
        assert {k: d[k] for k in want} == want and "table" in src["i_max"], (value, d)


def test_whether_a_buck_needs_a_catch_diode_is_read_however_it_is_written():
    """Descriptions in the words that KiCad's libraries and makers use. Catches: 'non synchronous' with a space read as synchronous, so a missing catch
    diode isn't named; 'a synchronous buck' read as asynchronous."""
    def gen(rng):
        need = rng.random() < 0.5
        word = rng.choice(["non-synchronous", "nonsynchronous", "non synchronous", "Non-Synchronous", "asynchronous", "not synchronous"] if need else ["synchronous", "a synchronous", "Synchronous"])
        return {"need": need, "text": f"{rng.choice(['3A', '2MHz', '', '4.5 to 28V input,'])} {word} {rng.choice(['step-down', 'buck converter', 'Step Down Regulator'])}, SOT-23"}
    P.matches_reference(lambda c: _S()._needs_catch({"value": "XYZ1", "description": c["text"]}), lambda c: c["need"], gen, seeds=range(60))
    assert _S()._needs_catch({"value": "XYZ1", "description": "3A buck converter"}) is None


def test_a_regulator_behind_a_fuse_knows_what_the_plug_brings(work):
    """VBUS comes in by J1, its range given in the intent's nets, and the regulator stands behind a fuse or a ferrite. Catches: "no voltage known for VF: give it in
    rails" for a board whose intent says it. A range for a net that no connector is on is a wish, and not taken."""
    import _validation as V
    plug = ("Connector_Generic:Conn_01x02", "IN", "")
    ldo = ("Regulator_Linear:AMS1117-3.3", "AMS1117-3.3", "Package_TO_SOT_SMD:SOT-223-3_TabPin2")
    for ref in ("F1", "FB1"):
        sch = V.schematic(work / ref, {"J1": plug, ref: "1A", "U1": ldo}, {"VBUS": ["J1.1", f"{ref}.1"], "GND": ["J1.2", "U1.1"], "VF": [f"{ref}.2", "U1.3"], "+3V3": ["U1.2"]})
        at = lambda it, s=sch: {f["check"]: f["value"] for f in _S().check_stress(s, {**it, "loads": {"+3V3": 0.1}})["findings"] if f["part"] == "U1"}  # noqa: E731
        as_rail, as_net = at({"rails": {"VBUS": {"min": 4.7, "max": 5.5}}}), at({"nets": {"VBUS": [4.7, 5.5]}})
        assert as_net == as_rail and "linear_heat" in as_net, (as_rail, as_net)
        assert "linear_heat" not in at({"nets": {"VF": [4.7, 5.5]}})
