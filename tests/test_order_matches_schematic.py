"""An order package is for the circuit that was drawn, and a check nobody made never reads as a pass.

Found on the two-stick gamepad: C11 deleted from the board only, a value changed or a net moved in
the schematic only, and even every schematic file deleted, all gave fab_package ok: true with no
word of it. KiCad reports board-against-schematic differences as warnings, and an absent (or
unreadable) schematic as an empty list, which counted as "0 differences". And _assembled left out
every part whose reference begins with H, MH, FID or TP: LED HL1 was missing from the BOM and the
placement file.
"""
from __future__ import annotations

import csv
import json
import re
import shutil
import subprocess
from pathlib import Path

import pcbnew

import kicad_mcp  # noqa: F401
from conftest import ROOT
from kicad_mcp import fab as F
from kicad_mcp.app import KICAD_CLI, forget, load, load_footprint
from kicad_mcp.board import delete_footprint
from kicad_mcp.cli_tools import DRC_ERROR_KINDS, PARITY_KINDS, SILK_KINDS, run_drc, run_erc
from kicad_mcp.project import create_project
from kicad_mcp.routing import fill_zones
from kicad_mcp.schematic import add_symbol, label_pin
from kicad_mcp.verdict import unchecked, verdict

GAMEPAD = ROOT / "examples" / "gamepad-two-stick" / "board"


def _call(tool, *a, **k):
    return getattr(tool, "fn", tool)(*a, **k)


def _gamepad(work) -> tuple[str, Path]:
    d = work / "g"
    shutil.copytree(GAMEPAD, d)
    return str(d / "gamepad.kicad_pcb"), d / "gamepad.kicad_sch"


def _order(pcb, *waive):
    return _call(F.fab_package, pcb, waive=["unsourced", *waive])   # the example's own, unrelated block


def _codes(res):
    return [x["code"] for x in res.get("blocked_by", [])]


def _swap(sch: Path, old: str, new: str):
    text = sch.read_text(encoding="utf-8")
    assert old in text, old
    sch.write_text(text.replace(old, new, 1), encoding="utf-8")


def _judge(pcb) -> list[str]:
    """KiCad's own word on the board against its schematic, not run_drc's: every difference it lists.
    Fails when KiCad did not make the comparison."""
    out = Path(pcb).with_name("judge.json")
    r = subprocess.run([str(KICAD_CLI), "pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity",
                        "-o", str(out), pcb], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    assert r.returncode == 0 and "schematic parity issues" in r.stdout, r.stdout + r.stderr
    return [v["description"] for v in json.loads(out.read_text(encoding="utf-8"))["schematic_parity"]]


def _files(res) -> tuple[dict[str, str], set[str]]:
    """{ref: part number} of the BOM file and the refs of the placement file, read from disk."""
    with open(res["bom"], newline="", encoding="utf-8") as f:
        bom = [(r, row["LCSC Part #"]) for row in csv.DictReader(f) for r in row["Designator"].split(",")]
    with open(res["cpl"], newline="", encoding="utf-8") as f:
        cpl = [row["Designator"] for row in csv.DictReader(f)]
    assert len(dict(bom)) == len(bom) and len(set(cpl)) == len(cpl), "a part listed twice"
    assert set(dict(bom)) == set(cpl), set(dict(bom)) ^ set(cpl)
    return dict(bom), set(cpl)


def _manifest(res) -> dict:
    return json.loads((Path(res["dir"]) / F.MANIFEST).read_text(encoding="utf-8"))


def _edit_part(pcb, sch: Path, ref: str, new_ref: str | None = None):
    """Take a part's number off, and rename it if asked, in the board and the schematic alike."""
    b = pcbnew.LoadBoard(pcb)
    fp = b.FindFootprintByReference(ref)
    assert F._field(fp, F._PART_FIELDS), f"{ref} has no part number to take off"
    for name in F._PART_FIELDS:
        if fp.HasField(name):
            fp.SetField(name, "")
    text = sch.read_text(encoding="utf-8")
    at = text.index(f'(property "Reference" "{ref}"')
    end = text.find("\n\t(symbol", at)
    block = text[at:end if end > 0 else len(text)]
    cut = re.sub(r'(\(property "(?:LCSC|LCSC Part|LCSC Part #)" )"[^"]*"', r'\1""', block)
    assert cut != block, block[:400]
    text = text.replace(block, cut, 1)
    if new_ref:
        fp.SetReference(new_ref)
        for net in b.GetNetInfo().NetsByNetcode().values():     # KiCad names an unlabelled net after a pin on it
            net.SetNetname(net.GetNetname().replace(f"Net-({ref}-", f"Net-({new_ref}-"))
        text = text.replace(f'"Reference" "{ref}"', f'"Reference" "{new_ref}"').replace(
            f'(reference "{ref}")', f'(reference "{new_ref}")')
    b.Save(pcb)
    forget(pcb)
    sch.write_text(text, encoding="utf-8")


def _set_field(b, ref, name, text):
    """A hidden field, as KiCad's sync leaves it: a visible one would be silk on the parts around."""
    fp = b.FindFootprintByReference(ref)
    fp.SetField(name, text)
    for f in fp.GetFields():
        if f.GetName() == name:
            f.SetVisible(False)


def _ignore(pcb, *kinds):
    pro = Path(pcb).with_suffix(".kicad_pro")
    data = json.loads(pro.read_text(encoding="utf-8"))
    data["board"]["design_settings"]["rule_severities"].update(dict.fromkeys(kinds, "ignore"))
    pro.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _without_c11(pcb):
    """C11 off the board, and the copper areas filled again, as an edit on the board leaves them."""
    delete_footprint(pcb, "C11")
    _call(fill_zones, pcb)


def _blocked_naming(pcb, *names):
    assert _judge(pcb), "KiCad sees no difference: the fault was not made"
    res = _order(pcb)
    assert res["ok"] is False and _codes(res) == ["parity"], res
    why = res["blocked_by"][0]["why"]
    assert all(n in why for n in names), why
    assert res["checks"]["parity"]["status"] == "failed", res["checks"]
    assert not (Path(pcb).parent / "fab").exists(), "nothing is written while a blocker stands"


# ---------------------------------------------------------------- the board against its schematic
def test_the_untouched_example_still_ships_with_every_check_made(work):
    """Catches: a false difference on a good board, a check marked not checked that was made."""
    pcb, _ = _gamepad(work)
    res = _order(pcb)
    assert res["ok"] is True and res["placed_parts"] == 47, res
    assert _judge(pcb) == [] and res["not_checked"] == [] and "parts_without_part_number" not in res, res
    assert [a["code"] for a in res["accepted"]] == ["unsourced"], res["accepted"]
    bom, _ = _files(res)
    assert len(bom) == 47 and all(bom.values()), bom
    assert set(res["checks"]) == set(F.CHECKS)
    assert {c for c, v in res["checks"].items() if v["status"] != "passed"} == {"unsourced"}


def test_a_part_missing_from_the_board_stops_the_order(work):
    pcb, _ = _gamepad(work)
    _without_c11(pcb)
    _blocked_naming(pcb, "C11")
    res = _order(pcb, "parity")     # the user's own call: it ships, and it and its record keep saying so
    assert res["ok"] is True and res["checks"]["parity"]["status"] == "failed", res
    for said in (res["accepted"], _manifest(res)["accepted"]):
        assert any(a["code"] == "parity" and "C11" in a["why"] for a in said), said


def test_a_value_changed_only_in_the_schematic_stops_the_order(work):
    pcb, sch = _gamepad(work)
    m = re.search(r'\(property "Reference" "R1".*?\(property "Value" "([^"]+)"', sch.read_text(encoding="utf-8"), re.S)
    _swap(sch, m.group(0), m.group(0).replace(f'"Value" "{m.group(1)}"', '"Value" "47k"'))
    _blocked_naming(pcb, "Value (R1)")      # KiCad's text gives the board's value, not the new one


def test_a_value_changed_only_on_the_board_stops_the_order(work):
    pcb, _ = _gamepad(work)
    b = pcbnew.LoadBoard(pcb)
    b.FindFootprintByReference("R1").SetValue("999k")
    b.Save(pcb)
    forget(pcb)
    _blocked_naming(pcb, "Value (R1)")


def test_another_size_only_on_the_board_stops_the_order(work):
    """A 1206 where the schematic has a smaller resistor: same reference, value, pads and nets."""
    pcb, _ = _gamepad(work)
    b = pcbnew.LoadBoard(pcb)
    old = b.FindFootprintByReference("R1")
    new = load_footprint("Resistor_SMD:R_1206_3216Metric", work)
    assert new.GetFPID().GetUniStringLibId() != old.GetFPID().GetUniStringLibId()
    new.SetReference("R1")
    new.SetValue(old.GetValue())
    new.SetPath(old.GetPath())
    new.SetPosition(old.GetPosition())
    for f in old.GetFields():
        if f.GetName() not in ("Reference", "Value", "Footprint"):
            new.SetField(f.GetName(), f.GetText())
    for pad in new.Pads():
        pad.SetNet(old.FindPadByNumber(pad.GetNumber()).GetNet())
    b.Add(new)
    b.Delete(old)
    b.Save(pcb)
    forget(pcb)
    _call(fill_zones, pcb)
    res = _order(pcb, "drc", "unrouted", "silk_labels", "silk_edge")
    assert res["ok"] is False and _codes(res) == ["parity"], res
    assert "R1" in res["blocked_by"][0]["why"] and "R_1206_3216Metric" in res["blocked_by"][0]["why"], res


def test_two_nets_swapped_only_in_the_schematic_stop_the_order(work):
    """Each label for BTN_UP becomes BTN_DOWN and back: every part and value is as it was."""
    pcb, sch = _gamepad(work)
    text = sch.read_text(encoding="utf-8")
    first = re.search(r'label "BTN_UP"', text)
    second = re.search(r'label "BTN_DOWN"', text)
    a, b = sorted((first, second), key=lambda m: m.start())
    sch.write_text(text[:a.start()] + b.group(0) + text[a.end():b.start()] + a.group(0) + text[b.end():], encoding="utf-8")
    _blocked_naming(pcb, "BTN_UP", "BTN_DOWN", "Pad ", " of U1")


def test_a_part_only_on_the_board_stops_the_order(work):
    pcb, _ = _gamepad(work)
    b = pcbnew.LoadBoard(pcb)
    fp = load_footprint("Resistor_SMD:R_0805_2012Metric", work)
    fp.SetReference("R99")
    b.Add(fp)
    b.Save(pcb)
    forget(pcb)
    res = _order(pcb)
    assert res["ok"] is False and any(x["code"] == "parity" and "R99" in x["why"] for x in res["blocked_by"]), res


def test_waiving_everything_keeps_every_accepted_fault_on_record(work):
    """Catches: a waived check left out, so nobody hears what was accepted."""
    pcb, sch = _gamepad(work)
    _without_c11(pcb)
    text = sch.read_text(encoding="utf-8")
    sch.write_text(text[:text.rindex(")")] + '\t(label "NOWHERE" (at 20.32 20.32 0) (effects (font (size 1.27 1.27))) '
                   '(uuid "0b6f4a43-6a4c-4d5e-9c39-2f3a1e5b7c12"))\n)\n', encoding="utf-8")
    res = _call(F.fab_package, pcb, waive=["all"], assembly=False)
    assert res["ok"] is True, res
    for said in (res["accepted"], _manifest(res)["accepted"]):
        got = {a["code"]: a["why"] for a in said}
        assert "C11" in got["parity"] and "erc" in got, said


def test_every_erc_error_is_counted(work):
    """Four resistors wired to nothing are eight errors, not the first five of KiCad's list; a sheet
    whose list starts with warnings passed with errors further down (NodeX-F407 did: 26 items, 7 errors)."""
    p = create_project(str(work / "p"), "p")
    for i in range(4):
        add_symbol(p["schematic"], "Device:R", 50.8 + 25.4 * i, 50.8, ref=f"R{i + 1}", value="1k")
    res = _call(F.fab_package, p["board"])
    assert res["board"]["erc"]["errors"] == 8 and "erc" in _codes(res), res


# ---------------------------------------------------------------- nothing to compare with
def test_no_schematic_refuses_the_order(work):
    """Nothing says this board is the circuit that was drawn. ERC is only listed as not made."""
    pcb, sch = _gamepad(work)
    for f in sch.parent.glob("*.kicad_sch"):
        f.unlink()
    drc = run_drc(pcb)
    assert drc["schematic_parity"] is None and "gamepad.kicad_sch" in drc["schematic_parity_not_checked"], drc
    assert "parity_details" not in drc
    res = _order(pcb)
    assert res["ok"] is False and _codes(res) == ["parity"], res
    assert "could not be compared" in res["blocked_by"][0]["why"], res
    assert not (sch.parent / "fab").exists()
    for c in ("erc", "parity"):
        assert res["checks"][c]["status"] == "not checked" and res["checks"][c]["passed"] is None, res["checks"]
        assert any(n.startswith(f"{c}: no schematic") for n in res["not_checked"]), res["not_checked"]
    res = _order(pcb, "parity")
    assert res["ok"] is True and any(n.startswith("erc: ") for n in _manifest(res)["not_checked"]), res
    assert any("could not be compared" in a["why"] for a in _manifest(res)["accepted"]), _manifest(res)


def test_a_schematic_kicad_cannot_read_is_not_zero_differences(work):
    """kicad-cli prints a complaint, exits 0 and writes an empty parity list for a broken schematic."""
    pcb, sch = _gamepad(work)
    sch.write_text("(kicad_sch broken", encoding="utf-8")
    drc = run_drc(pcb)
    assert drc["schematic_parity"] is None and drc["schematic_parity_not_checked"], drc
    res = _order(pcb, "erc")
    assert res["ok"] is False and _codes(res) == ["parity"], res


def test_a_difference_the_project_ignores_refuses_the_order(work):
    """Severity 'ignore' takes a kind out of KiCad's report altogether."""
    pcb, _ = _gamepad(work)
    _without_c11(pcb)
    _ignore(pcb, "missing_footprint")
    res = _order(pcb)
    assert res["ok"] is False and _codes(res) == ["parity"], res
    assert any(n.startswith("parity:") and "missing_footprint" in n for n in res["not_checked"]), res


def test_an_ignored_field_difference_is_told_but_does_not_refuse(work):
    """A note in a field changes nothing that is made. Catches: every ignored kind refusing the order,
    or this one passing as compared."""
    pcb, _ = _gamepad(work)
    b = pcbnew.LoadBoard(pcb)
    _set_field(b, "R1", "Note", "on the board only")
    b.Save(pcb)
    forget(pcb)
    _ignore(pcb, "footprint_symbol_field_mismatch")
    res = _order(pcb)
    assert res["ok"] is True and res["checks"]["parity"]["status"] == "not checked", res
    for said in (res["not_checked"], _manifest(res)["not_checked"]):
        assert any(n.startswith("parity:") and "footprint_symbol_field_mismatch" in n for n in said), said


def test_another_part_number_refuses_whatever_the_project_ignores(work):
    """The board says one LCSC number and the schematic another, or only one of them has it. Catches: the
    wrong part ordered because KiCad was told to ignore field differences."""
    pcb, _ = _gamepad(work)
    _ignore(pcb, "footprint_symbol_field_mismatch")
    was = F._field(load(pcb).FindFootprintByReference("R1"), F._PART_FIELDS)
    for ref, name, text in (("R1", "LCSC", "C999999"), ("R1", "LCSC", ""), ("R1", "JLC Rotation Offset", "90")):
        b = pcbnew.LoadBoard(pcb)
        _set_field(b, ref, "LCSC", was)
        _set_field(b, ref, name, text)
        b.Save(pcb)
        forget(pcb)
        assert _judge(pcb) == [], "KiCad was told to ignore this"
        res = _order(pcb)
        assert res["ok"] is False and _codes(res) == ["parity"], (name, text, res)
        assert ref in res["blocked_by"][0]["why"] and (text or "none") in res["blocked_by"][0]["why"], res["blocked_by"]
        assert res["checks"]["parity"]["status"] == "failed", res["checks"]


def test_every_ignored_kind_that_changes_the_product_refuses(work):
    """Catches: a kind dropped from those that refuse. KiCad 10 sets none of them to 'ignore' itself."""
    pcb, _ = _gamepad(work)
    pro = Path(pcb).with_suffix(".kicad_pro")
    fresh = pro.read_text(encoding="utf-8")
    sev = json.loads(fresh)["board"]["design_settings"]["rule_severities"]
    assert all(sev[k] == "warning" for k in PARITY_KINDS), sev
    for kind in ("missing_footprint", "extra_footprint", "duplicate_footprints", "net_conflict", "footprint_symbol_mismatch"):
        pro.write_text(fresh, encoding="utf-8")
        _ignore(pcb, kind)
        res = _order(pcb)
        assert res["ok"] is False and _codes(res) == ["parity"] and kind in res["blocked_by"][0]["why"], (kind, res)


def test_a_fault_the_project_ignores_is_not_a_pass(work):
    """BTN_UP's tracks removed and 'unconnected_items' (and a silk kind) set to 'ignore': KiCad then
    finds nothing. Catches: its silence read as routed, or as no label on a pad."""
    pcb, _ = _gamepad(work)
    b = pcbnew.LoadBoard(pcb)
    cut = [t for t in b.GetTracks() if t.GetNetname() == "/BTN_UP"]
    assert cut
    for t in cut:
        b.Delete(t)
    b.Save(pcb)
    forget(pcb)
    assert "unrouted" in _codes(_order(pcb))
    _ignore(pcb, "unconnected_items", "silk_overlap", "shorting_items")
    res = _order(pcb)
    named = {n.split(":")[0]: n for n in res["not_checked"]}
    assert set(named) == {"unrouted", "silk_labels", "drc"}, res
    assert "unconnected_items" in named["unrouted"] and "shorting_items" in named["drc"], named


def test_a_four_layer_board_is_checked_and_a_copper_weight_without_limits_is_said(work):
    from kicad_mcp.pcb_models_stackup import set_stackup
    pcb, _ = _gamepad(work)
    b = pcbnew.LoadBoard(pcb)
    b.SetCopperLayerCount(4)
    b.Save(pcb)
    forget(pcb)
    res = _order(pcb)
    assert res["checks"]["fab_limits"]["passed"] is True and "4 copper" in res["board"]["fab_limits"]["held_to"], res
    _call(set_stackup, pcb, copper_thickness_mm=0.105)
    forget(pcb)
    res = _order(pcb)
    assert any(n.startswith("fab_limits:") and "3 oz" in n for n in res["not_checked"]), res


def test_a_fab_with_no_limits_on_record_is_said(work):
    pcb, _ = _gamepad(work)
    res = _call(F.fab_package, pcb, fab="generic", waive=["unsourced"], assembly=False)
    assert res["ok"] is True and [n.split(":")[0] for n in res["not_checked"]] == ["fab_limits"], res


def test_a_verdict_is_a_pass_only_when_the_check_was_made():
    assert verdict([])["passed"] is True
    assert verdict([], "no schematic") == {"status": "not checked", "passed": None, "why": "no schematic"}
    half = verdict(["x"], "half of it")     # a fault found, and more that nobody looked for
    assert half["passed"] is False and unchecked({"c": half}) == ["c: half of it"]
    assert unchecked({"c": verdict(["x"]), "d": verdict([])}) == []


def test_every_drc_kind_that_starts_as_an_error_is_watched_for_ignore():
    """Against the severities KiCad 10 itself wrote into the example's project. Catches: a kind left
    off the list, so ignoring it says nothing."""
    pro = json.loads((GAMEPAD / "gamepad.kicad_pro").read_text(encoding="utf-8"))
    sev = pro["board"]["design_settings"]["rule_severities"]
    assert {k for k, v in sev.items() if v == "error"} == set(DRC_ERROR_KINDS)
    assert set(PARITY_KINDS) | set(SILK_KINDS) <= set(sev)


def test_an_ignored_output_conflict_is_said(work):
    """Two outputs on one net are an ERC error; with pin_to_pin set to 'ignore' KiCad is silent."""
    p = create_project(str(work / "p"), "p")
    for i in (1, 2):
        add_symbol(p["schematic"], "74xGxx:74LVC1G14", 50.8 * i, 50.8, ref=f"U{i}", value="74LVC1G14")
        label_pin(p["schematic"], f"U{i}.4", "OUT")
    rep = run_erc(p["schematic"], max_items=None)
    assert any(d["type"] == "pin_to_pin" and d["severity"] == "error" for d in rep["details"]), rep
    assert "ignored_by_project" not in rep
    pro = Path(p["project"])
    data = json.loads(pro.read_text(encoding="utf-8"))
    data.setdefault("erc", {}).setdefault("rule_severities", {})["pin_to_pin"] = "ignore"
    pro.write_text(json.dumps(data), encoding="utf-8")
    rep = run_erc(p["schematic"], max_items=None)
    assert not any(d["type"] == "pin_to_pin" for d in rep["details"]) and rep["ignored_by_project"] == ["pin_to_pin"], rep


def test_a_fault_found_does_not_hide_what_was_not_looked_for(work):
    pcb, _ = _gamepad(work)
    _without_c11(pcb)
    _ignore(pcb, "extra_footprint")
    res = _order(pcb, "parity")
    assert res["ok"] is True and any("C11" in a["why"] for a in res["accepted"]), res
    assert any(n.startswith("parity:") and "extra_footprint" in n for n in _manifest(res)["not_checked"]), _manifest(res)


def test_two_nets_joined_under_two_names_stop_the_order(work):
    """Two labels on one spot: KiCad only warns, and the board follows the schematic, so parity sees nothing. Catches:
    the shorted board ordered, as the saved NodeX could be; and a net with one name refused."""
    p = create_project(str(work / "j"), "j")
    sch = p["schematic"]
    for i, ref in enumerate(("R1", "R2")):
        add_symbol(sch, "Device:R", 50.8 + 25.4 * i, 50.8, ref=ref, value="10k")
        for pin, net in (("1", "A"), ("2", "B")):
            label_pin(sch, f"{ref}.{pin}", net)

    def erc():
        res = _call(F.fab_package, p["board"], waive=[c for c in F.CHECKS if c != "erc"])
        return [x for x in res.get("blocked_by", []) if x["code"] == "erc"]
    assert erc() == []
    label_pin(sch, "R1.1", "OTHER", stub_mm=7.62)  # further out on the wire: label_pin refuses two names on one point
    said, = erc()
    assert "1 ERC error" in said["why"] and "OTHER" in said["why"] and "exclude" in said["fix"], said


# ---------------------------------------------------------------- what counts as a part
def _fp(work, lib, ref, attrs=None, **fields):
    fp = load_footprint(lib, work)
    fp.SetReference(ref)
    if attrs is not None:
        fp.SetAttributes(attrs)
    for k, v in fields.items():
        fp.SetField(k, v)
    return fp


def test_a_part_is_told_by_its_footprint_not_its_reference(work):
    """Every reference here starts with a letter that used to drop it, or is a bare feature under a
    reference that did not; the attributes are cleared, as on a board drawn before KiCad set them."""
    led, smd, tht = "LED_SMD:LED_0805_2012Metric", pcbnew.FP_SMD, pcbnew.FP_THROUGH_HOLE
    cases = [("HL1", led, None, True), ("H2", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", None, True),
             ("TP1", "TestPoint:TestPoint_Keystone_5000-5004_Miniature", None, True),
             ("MH3", "Resistor_SMD:R_0805_2012Metric", None, True),
             ("TP2", "TestPoint:TestPoint_Pad_D1.0mm", smd, False),
             ("H1", "MountingHole:MountingHole_3.2mm_M3", tht, False),
             ("X9", "MountingHole:MountingHole_3.2mm_M3", tht, False),
             ("FID1", "Fiducial:Fiducial_1mm_Mask2mm", smd, False),
             ("HL2", led, smd | pcbnew.FP_EXCLUDE_FROM_BOM, False),
             ("HL3", led, smd | pcbnew.FP_BOARD_ONLY, False)]
    got = {ref: F._assembled(_fp(work, lib, ref, attrs)) for ref, lib, attrs, _ in cases}
    assert got == {ref: want for ref, _, _, want in cases}
    assert F._assembled(_fp(work, "MountingHole:MountingHole_3.2mm_M3", "H5", tht, LCSC="C1234")) is True  # a bought standoff
    own = _fp(work, "TestPoint:TestPoint_Pad_D1.0mm", "J7", smd)     # a test pad under a name of the user's own
    own.SetFPID(pcbnew.LIB_ID("mine", "Probe"))
    assert F._assembled(own) is True        # nothing says it is bare: better listed than lost
    for pad in own.Pads():
        pad.SetProperty(pcbnew.PAD_PROP_TESTPOINT)
    assert F._assembled(own) is False


def test_an_led_called_hl1_is_in_the_bom_and_the_placement_file(work):
    """The gamepad's own LED renamed HL1 with its number taken off (a number kept it in before), in
    both files. The order is written, holds it, and names it as a part with no number."""
    pcb, sch = _gamepad(work)
    led = next(f.GetReference() for f in pcbnew.LoadBoard(pcb).GetFootprints()
               if "LED" in f.GetFPID().GetLibItemName().wx_str().upper())
    _edit_part(pcb, sch, led, "HL1")
    assert _judge(pcb) == []
    res = _order(pcb)
    assert res["ok"] is True and res["parts_without_part_number"] == ["HL1"], res
    bom, _ = _files(res)
    assert bom["HL1"] == "" and led not in bom and len(bom) == 47, bom


def test_a_part_whose_number_was_removed_is_named(work):
    pcb, sch = _gamepad(work)
    _edit_part(pcb, sch, "R1")
    assert _judge(pcb) == []
    res = _order(pcb)
    assert res["ok"] is True and res["parts_without_part_number"] == ["R1"], res
    assert _files(res)[0]["R1"] == ""


def test_a_panel_has_no_schematic_and_is_not_refused_for_it(work):
    """Catches: every panel refused, and told to put a schematic beside it. A plain board without one still is."""
    from kicad_mcp.panelize import panelize
    pcb, _ = _gamepad(work)
    panel = str(work / "panel" / "panel.kicad_pcb")
    _call(panelize, pcb, panel, rows=1, cols=2)
    res = _order(panel)
    assert "parity" not in (_codes(res) if not res["ok"] else []), res["blocked_by"]
    for c in ("erc", "parity"):
        assert res["checks"][c]["status"] == "not checked" and "single board" in res["checks"][c]["why"], res["checks"]
