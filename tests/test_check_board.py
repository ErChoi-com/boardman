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
import re
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.design.project import create_project

SECTIONS = ("erc", "voltages", "design", "worst_case", "stress", "signals", "analog", "drawing", "pcb", "copper")
_RFP = "Resistor_SMD:R_0805_2012Metric"
G = 2.54  # every part on a 2.54 mm multiple, >= 30 mm apart, so the drawing section has nothing to say
INTENT = {"rails": {"+5V": 5}, "nets": {"MID": "2.5±5%"}}
_n = [0]


def _D():
    from kicad_mcp.checks import design_check as D  # imported late: the module is written in parallel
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
        assert s["passed"] is {"passed": True, "failed": False}.get(s["status"]), (name, s)
        assert s["status"] in ("passed", "failed", "not checked", "partly checked", "doesn't apply"), (name, s)
        assert (s["passed"] is False) is bool(s["failures"]), (name, s)
        assert s.get("why") if s["passed"] is None else not (s["passed"] and s.get("why")), (name, s)
        assert not s.get("skipped") or s["passed"] is None, (name, s)
        listed = "not_applicable" if s["status"] == "doesn't apply" else "not_checked"
        assert any(n.startswith(f"{name}: ") for n in out[listed]) or s["passed"] is not None, (name, out)
    ends = {s["status"] for s in secs.values()} - {"doesn't apply"}
    want = ("failed" if "failed" in ends else "passed" if ends == {"passed"} else
            "partly checked" if ends & {"passed", "partly checked"} else "not checked")
    assert out["status"] == want and out["passed"] is {"passed": True, "failed": False}.get(want), (want, out)
    assert (out["passed"] is False) is bool(out["failures"]), out
    assert out["not_looked_at"], out
    for f in out["failures"]:
        sec = f.split(":", 1)[0]
        assert sec in secs and ":" in f, f"failure does not start with a section name: {f!r}"


# ----------------------------------------------------------------------------- tests

def test_clean_board_passes_every_section(work):
    """The clean board, given as .kicad_pro, .kicad_sch or the project folder, passes every section
    that has something to look at (no board and no chip here), and one sentence names the rest. Catches: a section missing from the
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
        assert checked == set(SECTIONS) - {"analog", "signals", "pcb", "copper"}, out["not_checked"]
        for n in ("analog", "signals"):
            assert out["sections"][n]["status"] == "doesn't apply", out["sections"][n]
        assert out["status"] == "partly checked" and not bad, bad
        assert out["why"] == ("No problems found in erc, voltages, design, worst_case, stress, drawing. "
                              "Not checked: pcb, copper."), out["why"]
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
        assert out["status"] == "partly checked", out["failures"]
        assert "design: you asked to skip it" in out["not_checked"], out["not_checked"]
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
        assert out["status"] == ("partly checked" if c[2] else "failed"), out["failures"]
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
    assert out["sections"]["design"]["status"] == "doesn't apply" and out["status"] == "not checked", out


def test_an_empty_schematic_passes_nothing(work):
    """Catches: ERC, voltages, signals or the drawing of a sheet with no parts read as a pass."""
    out = _D().check_board(create_project(str(work / "empty"), "b")["project"], {})
    assert out["passed"] is None and out["failures"] == [], out
    assert {n: s["status"] for n, s in out["sections"].items()} == dict.fromkeys(SECTIONS, "not checked"), out


def test_each_section_with_nothing_to_judge_says_so(work):
    """One resistor from nowhere to nowhere, on a board. Catches: stress, worst_case or copper (a
    rail named, no load on it) with no finding read as a pass."""
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    p = create_project(str(work / "one"), "b")
    SC.add_symbol(p["schematic"], "Device:R", 24 * G, 24 * G, ref="R1", value="10k", footprint=_RFP)
    SC.label_pin(p["schematic"], "R1.1", "FLOAT")
    sync_pcb_from_schematic(p["schematic"], p["board"])
    for name, intent in (("stress", {}), ("worst_case", {"nets": {"FLOAT": [1, 2]}}), ("copper", {"rails": {"FLOAT": 5}})):
        s = _D().check_board(p["project"], intent, skip=[x for x in SECTIONS if x != name])["sections"][name]
        assert s["passed"] is None and s["why"] and not s.get("skipped"), (name, s)


def test_two_nets_joined_by_two_names_fail_unless_meant(work):
    """Two labels on one spot short their nets, and KiCad only warns. Catches: the section passing a board with
    shorted nets, and a join its designer excluded in KiCad still refused."""
    p = _clean(work)
    SC.label_pin(p["schematic"], "R1.2", "OTHER")  # R1.2 is on MID already
    only = [s for s in SECTIONS if s != "erc"]
    erc = _D().check_board(p["project"], INTENT, skip=only)["sections"]["erc"]
    assert not erc["passed"] and any("multiple_net_names" in f and "MID" in f and "OTHER" in f for f in erc["failures"]), erc

    pro = Path(p["project"])
    data = json.loads(pro.read_text(encoding="utf-8"))
    rep = json.loads(Path(p["schematic"]).with_suffix(".erc.json").read_text(encoding="utf-8"))
    v, = [v for s in rep["sheets"] for v in s["violations"] if v["type"] == "multiple_net_names"]
    at = [str(round(v["items"][0]["pos"][k] * 1e4)) for k in "xy"]
    data.setdefault("erc", {})["erc_exclusions"] = [
        ["|".join(["multiple_net_names", *at, *(i["uuid"] for i in v["items"]), rep["sheets"][0]["uuid_path"], "", ""]), "meant"]]
    pro.write_text(json.dumps(data), encoding="utf-8")
    erc = _D().check_board(p["project"], INTENT, skip=only)["sections"]["erc"]
    assert erc["passed"] and any("multiple_net_names" in w and "OTHER" in w for w in erc["warnings"]), erc

    # MID is on two labels and KiCad names either, another on the next run: the exclusion holds for the other one too
    first = v["items"][0]["uuid"]
    other, = [m for m in re.findall(r'\(label "MID".*?\(uuid "([^"]+)"', Path(p["schematic"]).read_text(encoding="utf-8"), re.S)
              if m != first]
    data["erc"]["erc_exclusions"][0][0] = data["erc"]["erc_exclusions"][0][0].replace(first, other)
    pro.write_text(json.dumps(data), encoding="utf-8")
    erc = _D().check_board(p["project"], INTENT, skip=only)["sections"]["erc"]
    assert erc["passed"] and len([w for w in erc["warnings"] if "multiple_net_names" in w]) == 1, erc

    SC.label_pin(p["schematic"], "R3.2", "THIRD")  # another join, not excluded
    erc = _D().check_board(p["project"], INTENT, skip=only)["sections"]["erc"]
    assert not erc["passed"] and len(erc["failures"]) == 1 and "THIRD" in erc["failures"][0], erc


def test_a_net_named_again_in_another_way_is_told_and_two_supplies_joined_fail(work):
    """A local name for a rail and for a global net is common practice. Catches: such a board refused, or the second
    name not told; two different power symbols on one net let through as well."""
    only = [s for s in SECTIONS if s != "erc"]
    p = _clean(work)
    SC.label_pin(p["schematic"], "R1.1", "VIN")                      # +5V's local name
    SC.label_pin(p["schematic"], "R1.2", "ADC_IN", kind="global")    # MID's global one
    erc = _D().check_board(p["project"], INTENT, skip=only)["sections"]["erc"]
    said = [w for w in erc["warnings"] if "multiple_net_names" in w]
    assert erc["passed"] and any("VIN" in w for w in said) and any("ADC_IN" in w for w in said), erc
    p = _clean(work)
    SC.add_symbol(p["schematic"], "Device:R", 56 * G, 24 * G, ref="R4", value="10k", footprint=_RFP)
    SC.connect_power(p["schematic"], "R4.1", "+3V3")
    SC.connect_power(p["schematic"], "R4.1", "+1V8")
    erc = _D().check_board(p["project"], INTENT, skip=only)["sections"]["erc"]
    assert any("multiple_net_names" in f and "+3V3" in f and "+1V8" in f for f in erc["failures"]), erc


def test_a_label_with_a_hash_in_its_name_is_no_power_symbol():
    same = _D()._same_kind_of_name
    assert same(["Label 'CS#1'", "Label 'MID'"]) and same(["Symbol #PWR01 Pin 1 [Line]", "Symbol #PWR02 Pin 1 [Line]"])
    assert not same(["Symbol #PWR01 Pin 1 [Line]", "Label 'VIN#1'"]) and not same(["Global Label 'A'", "Label 'B'"])


def test_an_error_behind_hundreds_of_warnings_is_not_lost(work, monkeypatch):
    """KiCad's report of a big board is long, and its errors can come last. Catches: only the first 500 read, in the
    ERC and in the DRC, and the board passed."""
    from kicad_mcp.checks import cli_tools as C
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    p = _clean(work)
    sync_pcb_from_schematic(p["schematic"], p["board"])
    real = C.cli

    def cli(*args, **kw):
        said = real(*args, **kw)
        out = Path(args[args.index("-o") + 1]) if "-o" in args else None
        if out and args[1] in ("erc", "drc") and out.suffix == ".json":
            rep = json.loads(out.read_text(encoding="utf-8"))
            into = rep["sheets"][0]["violations"] if args[1] == "erc" else rep["violations"]
            into += [{"type": "t", "severity": "warning", "description": f"warning {i}", "items": []} for i in range(3000)]
            into.append({"type": "last_one", "severity": "error", "description": "the only error", "items": []})
            out.write_text(json.dumps(rep), encoding="utf-8")
        return said
    monkeypatch.setattr(C, "cli", cli)
    secs = _D().check_board(p["project"], INTENT, skip=[s for s in SECTIONS if s not in ("erc", "pcb")])["sections"]
    for name in ("erc", "pcb"):
        assert any("last_one" in f for f in secs[name]["failures"]), (name, secs[name]["failures"][:5])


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
    from kicad_mcp.checks import cli_tools
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    p = _clean(work)
    sync_pcb_from_schematic(p["schematic"], p["board"])
    real = cli_tools.run_drc
    monkeypatch.setattr(cli_tools, "run_drc", lambda *a, **k: {
        **real(*a, **k), "schematic_parity": None, "schematic_parity_not_checked": "could not read it"})
    out = _D().check_board(p["project"], INTENT, skip=[s for s in SECTIONS if s != "pcb"])
    assert "pcb: schematic against PCB: could not read it" in out["not_checked"], out["not_checked"]


def _header_and_two_resistors(work):
    """J1 - R1 - R2 - J1: three connected parts, no chip, no rail with a voltage."""
    p = create_project(str(work / "three"), "b")
    sch = p["schematic"]
    SC.add_symbol(sch, "Connector_Generic:Conn_01x02", 24 * G, 24 * G, ref="J1", value="IN",
                  footprint="Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical")
    for ref, y in (("R1", 24), ("R2", 40)):
        SC.add_symbol(sch, "Device:R", 40 * G, y * G, ref=ref, value="10k", footprint=_RFP)
    for pin, net in (("J1.1", "A"), ("R1.1", "A"), ("R1.2", "B"), ("R2.1", "B"), ("R2.2", "C"), ("J1.2", "C")):
        SC.label_pin(sch, pin, net)
    return p


def test_a_board_that_was_mostly_not_checked_does_not_pass(work):
    """Three parts with no voltage and no chip, and an empty project's ERC. Catches: the whole board
    'passed' because the few sections that looked found nothing, and voltages or signals 'passed'
    with nothing to judge."""
    out = _D().check_board(_header_and_two_resistors(work)["project"], {})
    _shape_ok(out)
    assert out["status"] == "partly checked" and out["passed"] is None, out
    assert out["sections"]["voltages"]["status"] == "not checked", out["sections"]["voltages"]
    assert "voltages" in out["why"].split("Not checked:")[1], out["why"]
    from kicad_mcp.checks.check_voltages import check_voltages
    from kicad_mcp.checks.signals import check_signals
    sch = _header_and_two_resistors(work / "again")["schematic"]
    for res in (check_voltages(sch), check_signals(sch, {})):
        assert res["passed"] is None and res["why"], res


def _with(work, name, lib, **nets):
    p = create_project(str(work / name), "b")
    SC.add_symbol(p["schematic"], lib, 40 * G, 40 * G, ref={"Sen": "U1", "Con": "J1", "Dev": "D1"}.get(lib[:3], "U1"), value="X")
    for pin, net in nets.items():
        SC.label_pin(p["schematic"], pin.replace("_", ".", 1), net)
    return p


def test_a_part_left_unconnected_still_has_its_checks(work):
    """A USB-C socket with its CC pins open, an I2C sensor with no pull-ups, an amplifier and a TVS
    with no analog intent. Catches: 'doesn't apply' said because no net or finding came up."""
    only = lambda n: [s for s in SECTIONS if s != n]  # noqa: E731
    for name, lib, nets, sec in (
            ("usb", "Connector:USB_C_Receptacle_USB2.0_16P", {"J1_A4": "VBUS", "J1_A1": "GND"}, "design"),
            ("i2c", "Sensor:BME280", {"U1_3": "SDA_X", "U1_4": "CLK_X"}, "design"),
            ("amp", "Amplifier_Operational:MCP6001-OT", {"U1_1": "OUT"}, "analog"),
            ("tvs", "Device:D_TVS", {"D1_1": "IN"}, "analog")):
        s = _D().check_board(_with(work, name, lib, **nets)["project"], {}, skip=only(sec))["sections"][sec]
        if name == "usb":    # open CC pins are a fault of the board, not a gap in the check
            assert s["status"] == "failed" and len(s["failures"]) == 2, s
            assert not any("worst case" in f or "0.0" in f for f in s["failures"]), s
            assert all(f.startswith(f"usb_cc_open: J1 CC{i}") for i, f in enumerate(sorted(s["failures"]), 1)), s
        else:
            assert s["status"] in ("not checked", "partly checked") and not s["failures"], (name, s)


def test_doesnt_apply_says_what_was_looked_for(work):
    p = _header_and_two_resistors(work)
    out = _D().check_board(p["project"], {})
    for name, part in (("design", "no LED, crystal"), ("analog", "no amplifier"), ("signals", "no chip")):
        s = out["sections"][name]
        assert s["status"] == "doesn't apply" and s["passed"] is None and part in s["why"], s
        assert any(n.startswith(f"{name}: ") for n in out["not_applicable"]), out["not_applicable"]
        assert not any(n.startswith(f"{name}: ") for n in out["not_checked"]) and name not in out["why"], out["why"]


def test_the_whole_is_passed_only_when_all_that_applies_passed():
    from kicad_mcp.checks.verdict import not_there, overall, verdict
    ok, bad, gap, half, none = verdict([]), verdict(["x"]), verdict([], "w"), verdict([], "w", partly=True), not_there("no such part")
    for checks, want in (((ok, ok), "passed"), ((ok, none), "passed"), ((none, none), "not checked"), ((ok, gap), "partly checked"),
                         ((ok, half), "partly checked"), ((half,), "partly checked"), ((gap, none), "not checked"),
                         ((ok, bad), "failed"), ((bad, gap), "failed"), ((), "not checked")):
        out = overall({f"c{i}": c for i, c in enumerate(checks)})
        assert out["status"] == want and out["passed"] is {"passed": True, "failed": False}.get(want), (checks, out)
        assert ("why" in out) is (want != "passed"), out
        assert want != "failed" or out["why"].startswith("Failed: c"), out      # what failed comes first


def test_a_filter_of_plain_parts_is_an_analog_circuit(work):
    """J1 - R1 - OUT with a capacitor to ground. Catches: 'doesn't apply: no amplifier' said of an RC filter."""
    p = _header_and_two_resistors(work)
    SC.add_symbol(p["schematic"], "Device:C", 56 * G, 40 * G, ref="C1", value="10n")
    SC.label_pin(p["schematic"], "C1.1", "B")
    SC.connect_power(p["schematic"], "C1.2", "GND")
    s = _D().check_board(p["project"], {}, skip=[x for x in SECTIONS if x != "analog"])["sections"]["analog"]
    assert s["status"] == "not checked", s


def test_a_part_nobody_recognises_is_never_called_absent():
    """The parts as the netlist gives them. Catches: 'no LED', 'no regulator' or 'no I2C' said of a project's own
    symbol, a part with another reference, or a bus known only by its net or pin names."""
    from types import SimpleNamespace
    D = _D()

    def board(parts, nets=("A", "B")):
        return SimpleNamespace(
            parts={r: {"lib": lib, "pins": {str(i): {"name": n} for i, n in enumerate(pins)}} for r, (lib, pins) in parts.items()},
            nets={n: [] for n in nets}, it={k: {} for k in ("filters", "regulators", "crystals", "i2c", "usb", "adc")},
            rail=lambda n: None, on=lambda n, k: [])
    r, hdr = ("Device:R", "12"), ("Connector_Generic:Conn_01x04", ["Pin_1", "Pin_2"])
    assert D._no_design_maths(board({"R1": r, "J1": hdr})) and D._no_analog(board({"R1": r, "J1": hdr}))
    for part in (("my_lib:AP2112K", ["VIN", "GND", "EN", "VOUT"]), ("my_lib:LED_RED", "KA"), ("Device:LED", "KA"),
                 ("Device:Crystal", "12"), ("Regulator_Linear:AP2112K-3.3", ["VIN"]), ("Connector:USB_C_Receptacle", ["CC1"]),
                 ("Connector_Generic:Conn_01x02", ["SDA", "SCL"]), ("74xx:FAKE", ["USB_DP"]), ("", "12"),
                 ("Switch:SW_Push_LED", "12AK"), ("Connector:RJ45_LED_Shielded", "12"), ("Switch:SW_MEC_5G_2LED", "12")):
        assert D._no_design_maths(board({"R1": r, "X9": part})) is None, part
    for net in ("I2C_SDA", "SCL1", "USB_DP", "D+", "sheet/CC1"):
        assert D._no_design_maths(board({"R1": r, "J1": hdr}, (net,))) is None, net
    for ref, part in (("VD1", ("Device:D_Schottky", "KA")), ("T1", ("my_lib:BC847", "BCE")), ("ZD1", ("my_lib:BZX84", "KA")),
                      ("U1", ("MCU_X:Y", ["IN+", "IN-"])), ("U2", ("Amplifier_Operational:LM358", "12")), ("RV1", ("Device:R_Potentiometer", "123")),
                      ("U3", ("Sensor_Temperature:LM35", ["VOUT"])), ("TH1", ("Device:Thermistor_NTC", "12")),
                      ("J2", ("Connector_Audio:AudioJack3", "TRS")), ("J3", ("Connector:Conn_Coaxial", "12"))):
        assert D._no_analog(board({"R1": r, ref: part})) is None, part


def test_signals_dont_apply_only_to_a_board_with_nothing_that_signals(tmp_path):
    """Catches: 'doesn't apply' said over a socket, a bus, a pair, a length rule, or a part nobody recognises."""
    from types import SimpleNamespace
    sch = tmp_path / "b.kicad_sch"

    def left(part=None, nets=("A", "B")):
        parts = {"R1": ("Device:R", "passive"), "J1": ("Connector_Generic:Conn_01x04", "passive"), "Q1": ("Transistor_FET:2N7002", "passive"),
                 "D1": ("Device:LED", "passive"), **({"X9": part} if part else {})}
        return _D()._signal_parts(SimpleNamespace(
            parts={r: {"lib": lib, "pins": {"1": {"name": "1", "type": t}}} for r, (lib, t) in parts.items()}, nets={n: [] for n in nets}), sch)
    assert left() == left(nets=("+5V", "GND", "/VIN", "Net-(R1-Pad1)", "LED_A", "OUT")) == []
    for part in (("Connector:USB_C_Receptacle", "passive"), ("Connector:RJ45", "passive"), ("Connector:Conn_Coaxial", "passive"),
                 ("my_lib:Thing", "passive"), ("LED:WS2812B", "passive"), ("", "passive"), ("Device:Crystal", "passive"),
                 ("Connector_Generic:Conn_01x02", "output"), ("MCU_ST_STM32F4:STM32F407VGTx", "bidirectional")):
        assert [x.split()[0] for x in left(part)] == ["X9"], part
    for nets in (("CAN_P", "CAN_N"), ("TX+", "TX-"), ("CAN_H", "CAN_L"), ("CANH", "CANL"), ("BUS_A", "BUS_B"), ("X_P1", "X_N1"), ("MOSI", "A"),
                 ("sheet/RX", "A"), ("SWDIO", "A"), ("I2S_BCK", "A"), ("SPI1_CLK", "A"), ("USB_DP", "A"), ("SDA", "A")):
        assert left(nets=nets), nets
    (tmp_path / "b.kicad_dru").write_text("(version 1)\n(rule clk (constraint length (max 30mm)))", encoding="utf-8")
    assert left() == ["a length rule in b.kicad_dru"]


def test_a_transistor_with_no_analog_intent_is_named_with_the_intent_to_give(work):
    """Catches: a transistor stage nobody looked at behind a reason that doesn't name it; an example the intent refuses."""
    import json
    import re
    p = create_project(str(work / "q"), "b")
    sch = p["schematic"]
    SC.add_symbol(sch, "Transistor_BJT:MMBT3904", 40 * G, 40 * G, ref="Q1", value="MMBT3904")
    for ref, x, nets in (("R1", 24, ("IN", "BASE")), ("R2", 56, ("+5V", "OUT"))):
        SC.add_symbol(sch, "Device:R", x * G, 24 * G, ref=ref, value="10k")
        SC.label_pin(sch, f"{ref}.1", nets[0])
        SC.label_pin(sch, f"{ref}.2", nets[1])
    SC.label_pin(sch, "Q1.1", "BASE")
    SC.label_pin(sch, "Q1.3", "OUT")
    SC.connect_power(sch, "Q1.2", "GND")
    s = _D().check_board(p["project"], {}, skip=[x for x in SECTIONS if x != "analog"])["sections"]["analog"]
    assert s["status"] == "not checked" and "Q1" in s["why"], s
    given = [json.loads(m) for m in re.findall(r'\{"analog".*?\}\}\}\}', s["why"])]
    assert [list(g["analog"]) for g in given] == [["clamp"], ["ac"]], s["why"]
    for g in given:
        assert "BASE" in json.dumps(g) and "OUT" in json.dumps(g)
        _D().load_intent(g, sch)


def _gate_pair(work, name, **power):
    """U1 drives U2's input; each chip's supply net from power."""
    p = create_project(str(work / name), "b")
    sch = p["schematic"]
    for i, ref in enumerate(("U1", "U2")):
        SC.add_symbol(sch, "74xGxx:74LVC1G14", (24 + 32 * i) * G, 24 * G, ref=ref, value="74LVC1G14")
        SC.label_pin(sch, f"{ref}.5", power[ref])
        SC.connect_power(sch, f"{ref}.3", "GND")
    SC.label_pin(sch, "U1.4", "SIG")
    SC.label_pin(sch, "U2.2", "SIG")
    return p


def test_a_gap_inside_a_section_keeps_it_from_passing(work):
    """Each section judges something and has to leave something. Catches: the gap swallowed, or only in the warnings."""
    def end(p, name, intent):
        out = _D().check_board(p["project"], intent, skip=[s for s in SECTIONS if s != name])
        return out["sections"][name], out

    p = _clean(work)        # MID is judged; FLOAT hangs on a capacitor, D9 is fed from a connector
    sch = p["schematic"]
    SC.add_symbol(sch, "Device:C", 56 * G, 24 * G, ref="C1", value="1u")
    SC.label_pin(sch, "C1.1", "FLOAT")
    SC.connect_power(sch, "C1.2", "GND")
    SC.add_symbol(sch, "Device:R", 72 * G, 24 * G, ref="R9", value="1k", footprint=_RFP)
    SC.add_symbol(sch, "Device:LED", 72 * G, 40 * G, ref="D9", value="LED")
    SC.add_symbol(sch, "Connector_Generic:Conn_01x02", 88 * G, 24 * G, ref="J9", value="IN")
    for pin, net in (("R9.1", "LX"), ("R9.2", "LXA"), ("D9.2", "LXA"), ("J9.1", "LX"), ("J9.2", "LX")):
        SC.label_pin(sch, pin, net)
    SC.connect_power(sch, "D9.1", "GND")
    two = {"rails": {"+5V": 5}, "nets": {"MID": "2.5±5%", "FLOAT": [1, 2]}}
    for name, says in (("voltages", "FLOAT"), ("worst_case", "FLOAT"), ("design", "D9")):
        s, out = end(p, name, two)
        assert s["status"] == "partly checked" and s["passed"] is None and says in s["why"], (name, s)
        assert out["status"] == "partly checked" and out["why"].startswith("No problems found in"), out["why"]

    known = _gate_pair(work, "known", U1="+3V3", U2="+3V3")
    s, _ = end(known, "signals", {"rails": {"+3V3": 3.3}})
    assert s["status"] == "passed", s
    sch = known["schematic"]        # a third gate, with a supply nobody knows
    SC.add_symbol(sch, "74xGxx:74LVC1G14", 88 * G, 24 * G, ref="U3", value="74LVC1G14")
    for pin, net in (("U3.5", "VODD"), ("U3.2", "SIG")):
        SC.label_pin(sch, pin, net)
    SC.connect_power(sch, "U3.3", "GND")
    s, _ = end(known, "signals", {"rails": {"+3V3": 3.3}})
    assert s["status"] == "partly checked" and "U3" in s["why"], s


def test_signals_with_nothing_compared_is_not_a_pass(work):
    """One gate, its input and output on a resistor each: no rule has anything to compare."""
    from kicad_mcp.checks.signals import check_signals
    p = create_project(str(work / "one"), "b")
    sch = p["schematic"]
    SC.add_symbol(sch, "74xGxx:74LVC1G14", 24 * G, 24 * G, ref="U1", value="74LVC1G14")
    for i, (pin, net) in enumerate((("U1.2", "IN"), ("U1.4", "OUT"))):
        SC.add_symbol(sch, "Device:R", (56 + 16 * i) * G, 24 * G, ref=f"R{i + 1}", value="10k")
        SC.label_pin(sch, pin, net)
        SC.label_pin(sch, f"R{i + 1}.1", net)
        SC.connect_power(sch, f"R{i + 1}.2", "GND")
    res = check_signals(sch, {})
    assert res["passed"] is None and res["why"] and not res["unknown"], res


def test_a_socket_whose_mouth_cant_be_told_is_not_checked(work):
    """A barrel jack in the middle of the board. Catches: check_board, and what fab_package reads of it, passing the board
    with only a warning, when nobody looked whether a plug can reach the jack."""
    from kicad_mcp.pcb.board import move_footprint, set_board_outline
    from kicad_mcp.checks.design_check import last_check
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    p = create_project(str(work / "jack"), "b")
    r = SC.add_symbol(p["schematic"], "Connector:Barrel_Jack", 24 * G, 24 * G, ref="J1", value="DC",
                      footprint="Connector_BarrelJack:BarrelJack_Horizontal")
    for pin in r["pins"]:
        SC.add_no_connect(p["schematic"], pin["pin"])
    set_board_outline(p["board"], 100, 100, 60, 50)
    sync_pcb_from_schematic(p["schematic"], p["board"])
    move_footprint(p["board"], "J1", 130, 125)
    out = _D().check_board(p["project"], {}, skip=[s for s in SECTIONS if s != "pcb"])
    assert any(g.startswith("pcb: ") and "edge connector J1" in g for g in out["not_checked"]), out["not_checked"]
    assert "edge connector J1" in out["sections"]["pcb"]["why"], out["sections"]["pcb"]
    said = last_check(p["board"])
    assert said["passed"] is None and "Only partly checked: pcb" in said["why"], said
    assert any("edge connector J1" in g for g in said["not_checked"]), said
