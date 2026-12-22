"""check_board passes a clean board in every section, and every real mistake fails it with a
failure that names the section that caught it and the part or net at fault.

check_board is the one call a designer runs before ordering boards: ERC, the DC voltages against
the intent, the design formulas, the tolerance worst case, the drawing and the PCB. If a mistake
slips through, or the failure does not say where it is, the gate is useless. So a small clean
board (a divider into MID and an LED with its resistor, power flags, an intent with MID's range)
must pass, and each mutation of it that a person really makes (wrong resistor, LED resistor too
small, a pin left open, a regulator set to the wrong voltage) must fail in the right section.

Each case runs kicad-cli and ngspice several times: few seeds.
"""
from __future__ import annotations

import json
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project

SECTIONS = ("erc", "voltages", "design", "worst_case", "stress", "signals", "analog", "drawing", "pcb", "copper")
_RFP = "Resistor_SMD:R_0805_2012Metric"
G = 2.54  # every part on a 2.54 mm multiple, >= 30 mm apart, so the drawing section has nothing to say
INTENT = {"rails": {"+5V": 5}, "nets": {"MID": "2.5±5%"}}
_n = [0]


def _D():
    from kicad_mcp import design_check as D  # imported late: the module is written in parallel
    return D


def _clean(work):
    """+5V -> R1 10k -> MID -> R2 10k -> GND, and +5V -> R3 1k -> LED_A -> D1 -> GND (3 mA), with
    PWR_FLAGs on +5V and GND so ERC is clean. Returns the create_project paths."""
    _n[0] += 1
    p = create_project(str(work / f"b{_n[0]}"), "b")
    sch = p["schematic"]
    SC.add_symbol(sch, "Device:R", 24 * G, 24 * G, ref="R1", value="10k", footprint=_RFP)
    SC.add_symbol(sch, "Device:R", 24 * G, 40 * G, ref="R2", value="10k", footprint=_RFP)
    SC.connect_power(sch, "R1.1", "+5V")
    SC.label_pin(sch, "R1.2", "MID")
    SC.label_pin(sch, "R2.1", "MID")
    SC.connect_power(sch, "R2.2", "GND")
    SC.add_symbol(sch, "Device:R", 40 * G, 24 * G, ref="R3", value="1k", footprint=_RFP)
    SC.add_symbol(sch, "Device:LED", 40 * G, 40 * G, ref="D1", value="LED", footprint="LED_SMD:LED_0805_2012Metric")
    SC.connect_power(sch, "R3.1", "+5V")
    SC.label_pin(sch, "R3.2", "LED_A")
    SC.label_pin(sch, "D1.2", "LED_A")
    SC.connect_power(sch, "D1.1", "GND")
    SC.add_power_flag(sch, "R1.1")
    SC.add_power_flag(sch, "R2.2")
    return p


def _divider_off(sch):
    SC.set_symbol_field(sch, "R2", "Value", "1k")  # MID = 0.45 V, wanted 2.5 V +-5 %


def _led_hot(sch):
    SC.set_symbol_field(sch, "R3", "Value", "100")  # (5 - 2) / 100 = 30 mA, past 20 mA


def _pin_open(sch):
    SC.add_symbol(sch, "Device:R", 56 * G, 24 * G, ref="R4", value="10k", footprint=_RFP)
    SC.connect_power(sch, "R4.1", "+5V")  # R4.2 left unconnected


def _regulator_off(sch):
    """LM317 meant to make +3V3, with 1k/1k feedback: 1.25*(1+1) + 50 uA*1k = 2.55 V."""
    SC.add_symbol(sch, "Regulator_Linear:LM317_TO-220", 72 * G, 24 * G, ref="U1", value="LM317",
                  footprint="Package_TO_SOT_THT:TO-220-3_Vertical")
    SC.add_symbol(sch, "Device:R", 88 * G, 32 * G, ref="R5", value="1k", footprint=_RFP)
    SC.add_symbol(sch, "Device:R", 88 * G, 48 * G, ref="R6", value="1k", footprint=_RFP)
    SC.connect_power(sch, "U1.3", "+12V")
    SC.connect_power(sch, "U1.2", "+3V3")
    SC.connect_power(sch, "R5.1", "+3V3")
    SC.label_pin(sch, "R5.2", "ADJ")
    SC.label_pin(sch, "U1.1", "ADJ")
    SC.label_pin(sch, "R6.1", "ADJ")
    SC.connect_power(sch, "R6.2", "GND")


# (name, mutate, sections that may catch it, names that may identify it)
MUTATIONS = [
    ("divider_off", _divider_off, {"voltages", "worst_case"}, ("MID",)),
    ("led_hot", _led_hot, {"design"}, ("D1", "R3")),
    ("pin_open", _pin_open, {"erc"}, ("R4",)),
    ("regulator_off", _regulator_off, {"design"}, ("U1",)),
]


def _shape_ok(out, skipped=()):
    """passed follows the sections, a skipped section is left out or marked skipped with no
    failures, every top-level failure is 'section: ...' of a section that reports it, and a section
    is passed only when it was checked: otherwise it says why, and so does the board's not_checked."""
    secs = out["sections"]
    assert set(SECTIONS) - set(skipped) <= set(secs) <= set(SECTIONS), sorted(secs)
    for name in set(skipped) & set(secs):
        assert secs[name].get("skipped") is True and not secs[name]["failures"], (name, secs[name])
        assert not any(f.startswith(f"{name}:") for f in out["failures"]), (name, out["failures"])
    for name, s in secs.items():
        assert s["passed"] is {"passed": True, "failed": False, "not checked": None}[s["status"]], (name, s)
        assert (s["passed"] is False) is bool(s["failures"]), (name, s)
        assert s.get("why") if s["passed"] is None else not (s["passed"] and s.get("why")), (name, s)
        assert not s.get("skipped") or s["passed"] is None, (name, s)
        assert any(n.startswith(f"{name}: ") for n in out["not_checked"]) or s["passed"] is not None, (name, out)
    assert out["passed"] is all(s["passed"] is not False for s in secs.values()), out
    assert out["passed"] is (not out["failures"]), out
    for f in out["failures"]:
        sec = f.split(":", 1)[0]
        assert sec in secs and ":" in f, f"failure does not start with a section name: {f!r}"


# ----------------------------------------------------------------------------- tests

def test_clean_board_passes_every_section(work):
    """The clean board, given as .kicad_pro, .kicad_sch or the project folder, passes with every
    section present and pcb skipped (no footprints placed). Catches: a section missing from the
    report, a false alarm on a correct design, a path form not understood."""
    def gen(rng):
        return rng.choice(["project", "schematic", "dir"])

    def f(form):
        p = _clean(work)
        path = {"project": p["project"], "schematic": p["schematic"], "dir": str(Path(p["project"]).parent)}[form]
        return _D().check_board(path, INTENT)

    def holds(form, out):
        _shape_ok(out)
        bad = {n: s["failures"] for n, s in out["sections"].items() if s["passed"] is False}
        checked = {n for n, s in out["sections"].items() if s["passed"]}
        assert checked == set(SECTIONS) - {"analog", "pcb", "copper"}, out["not_checked"]   # no analog intent, no board
        assert out["passed"] is True and not bad, bad
        assert out["sections"]["pcb"].get("skipped") is True, out["sections"]["pcb"]

    P.postcondition(f, gen, holds, seeds=range(3))


def test_real_mistakes_fail_in_the_right_section(work):
    """Each mutation of the clean board fails check_board, in a section that should catch it, with
    a failure naming the part or net. Catches: a wrong divider passing the voltage gate, an LED at
    30 mA passing, an open pin passing ERC, a regulator set to 2.5 V on a 3.3 V rail passing, and
    failures that do not say where the problem is."""
    def gen(rng):
        return MUTATIONS[rng.randrange(len(MUTATIONS))]

    def check(m):
        name, mutate, sections, names = m
        p = _clean(work)
        mutate(p["schematic"])
        out = _D().check_board(p["project"], INTENT)
        _shape_ok(out)
        assert out["passed"] is False, f"{name}: passed"
        hits = [f for f in out["failures"] if f.split(":", 1)[0] in sections and any(n in f for n in names)]
        assert hits, f"{name}: no failure in {sorted(sections)} naming {names}: {out['failures']}"
        for sec in sections & {f.split(":", 1)[0] for f in hits}:
            assert out["sections"][sec]["passed"] is False and out["sections"][sec]["failures"], out["sections"][sec]

    P.for_all(gen, check, seeds=range(8), min_cases=4)


def test_skip_leaves_sections_out(work):
    """skip=['design', 'stress'] on the LED-too-hot board drops the two sections that see the hot
    resistor (design: LED current; stress: R3's power over its derated rating) and with them the
    only failures (a section is left out, or kept and marked skipped); an unknown section name is a
    ValueError. Catches: skip ignored, a skipped section still failing the board, a misspelt skip
    silently checking nothing."""
    p = _clean(work)
    _led_hot(p["schematic"])

    def gen(rng):
        return rng.choice([["design"], ["design", "pcb"], ["design", "drawing", "erc"], ["desing"], ["design", 7]]) + ["stress"]

    def check(skip):
        if any(s not in SECTIONS for s in skip):
            try:
                _D().check_board(p["project"], INTENT, skip=skip)
            except (ValueError, TypeError):
                return
            raise AssertionError(f"skip={skip} was accepted")
        out = _D().check_board(p["project"], INTENT, skip=skip)
        _shape_ok(out, skipped=skip)
        assert out["passed"] is True, out["failures"]
        assert not any(f.startswith(("design:", "stress:")) for f in out["failures"]), out["failures"]

    P.for_all(gen, check, seeds=range(5))


def test_intent_json_in_the_project_is_used_when_intent_is_none(work):
    """intent.json beside the project says MID must be 3-4 V (it is 2.5 V): with intent=None the
    board fails naming MID; an explicit intent overrides the file; with no file it passes. Catches:
    intent.json never read, read even when an intent is passed, or a missing file being an error."""
    def gen(rng):
        return rng.choice([("file", None, False), ("file", INTENT, True), ("none", None, True)])

    def f(c):
        where, intent, _ = c
        p = _clean(work)
        if where == "file":
            (Path(p["project"]).parent / "intent.json").write_text(
                json.dumps({"rails": {"+5V": 5}, "nets": {"MID": [3.0, 4.0]}}), encoding="utf-8")
        return _D().check_board(p["project"], intent)

    def holds(c, out):
        _shape_ok(out)
        assert out["passed"] is c[2], out["failures"]
        if not c[2]:
            assert any(f.split(":", 1)[0] in ("voltages", "worst_case") and "MID" in f for f in out["failures"]), \
                out["failures"]

    P.postcondition(f, gen, holds, seeds=range(4))


def test_a_board_with_nothing_checked_does_not_pass(work):
    """Every section skipped, or the only one left with nothing in the intent to check: passed is
    None, never True. Catches: 'skipped' and 'nothing to check' counted as passes."""
    p = _clean(work)
    for skip, intent in ((list(SECTIONS), INTENT), ([s for s in SECTIONS if s != "worst_case"], {}),
                         ([s for s in SECTIONS if s != "pcb"], INTENT)):
        out = _D().check_board(p["project"], intent, skip=skip)
        assert out["passed"] is None and out["why"] and out["failures"] == [], out
        assert {n.split(":")[0] for n in out["not_checked"]} == set(SECTIONS), out["not_checked"]


def test_a_schematic_with_nothing_to_compute_is_not_a_design_pass(work):
    """Two parts with no formula behind them. Catches: all([]) of no findings read as a pass, in
    check_design and in check_board's design section."""
    p = create_project(str(work / "none"), "b")
    SC.add_symbol(p["schematic"], "Device:R", 24 * G, 24 * G, ref="R1", value="10k", footprint=_RFP)
    res = _D().check_design(p["schematic"], {})
    assert res["findings"] == [] and res["passed"] is None and res["why"], res
    out = _D().check_board(p["project"], {}, skip=[s for s in SECTIONS if s != "design"])
    assert out["sections"]["design"]["status"] == "not checked" and out["passed"] is None, out


def test_an_empty_schematic_passes_nothing(work):
    """Catches: ERC, voltages, signals or the drawing of a sheet with no parts read as a pass."""
    out = _D().check_board(create_project(str(work / "empty"), "b")["project"], {})
    assert out["passed"] is None and out["failures"] == [], out
    assert {n: s["status"] for n, s in out["sections"].items()} == dict.fromkeys(SECTIONS, "not checked"), out


def test_each_section_with_nothing_to_judge_says_so(work):
    """One resistor from nowhere to nowhere, on a board. Catches: stress, worst_case or copper (a
    rail named, no load on it) with no finding read as a pass."""
    from kicad_mcp.sync import sync_pcb_from_schematic
    p = create_project(str(work / "one"), "b")
    SC.add_symbol(p["schematic"], "Device:R", 24 * G, 24 * G, ref="R1", value="10k", footprint=_RFP)
    SC.label_pin(p["schematic"], "R1.1", "FLOAT")
    sync_pcb_from_schematic(p["schematic"], p["board"])
    for name, intent in (("stress", {}), ("worst_case", {"nets": {"FLOAT": [1, 2]}}), ("copper", {"rails": {"FLOAT": 5}})):
        s = _D().check_board(p["project"], intent, skip=[x for x in SECTIONS if x != name])["sections"][name]
        assert s["passed"] is None and s["why"] and not s.get("skipped"), (name, s)


def test_erc_errors_the_project_ignores_are_listed(work):
    p = _clean(work)
    _pin_open(p["schematic"])
    pro = Path(p["project"])
    data = json.loads(pro.read_text(encoding="utf-8"))
    data.setdefault("erc", {}).setdefault("rule_severities", {})["pin_not_connected"] = "ignore"
    pro.write_text(json.dumps(data), encoding="utf-8")
    out = _D().check_board(p["project"], INTENT, skip=[s for s in SECTIONS if s != "erc"])
    assert any(n.startswith("erc:") and "pin_not_connected" in n for n in out["not_checked"]), out


def test_a_board_kicad_cannot_compare_is_listed(work, monkeypatch):
    """The PCB section with DRC done and the schematic comparison not. Catches: None differences
    read as none found."""
    from kicad_mcp import cli_tools
    from kicad_mcp.sync import sync_pcb_from_schematic
    p = _clean(work)
    sync_pcb_from_schematic(p["schematic"], p["board"])
    real = cli_tools.run_drc
    monkeypatch.setattr(cli_tools, "run_drc", lambda *a, **k: {
        **real(*a, **k), "schematic_parity": None, "schematic_parity_not_checked": "could not read it"})
    out = _D().check_board(p["project"], INTENT, skip=[s for s in SECTIONS if s != "pcb"])
    assert "pcb: schematic against PCB: could not read it" in out["not_checked"], out["not_checked"]
