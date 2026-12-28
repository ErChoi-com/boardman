"""A netlist handed to design_from_netlist comes back out of the built schematic unchanged: the same
parts with the same footprints, the same pins grouped into the same nets, on any sheet split.

Agents describe designs as compact netlists to save tokens, so this tool is the only path from
their text to KiCad: a pin that lands on the wrong net, a net split across sheets that never meets,
a dropped part, or a bad input that half-builds a project would silently ruin a board.
"""
from __future__ import annotations

import os
from pathlib import Path

from quality import properties as P

from kicad_mcp.design import netlist_design as ND
from kicad_mcp.design.sync import get_netlist

ALLOWED = (ValueError, FileExistsError)

# a small real circuit: LDO + LED + divider into an op-amp buffer
BASE = """
@power
J1 Connector:Conn_01x02_Pin Conn_01x02 Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical
U1 Regulator_Linear:AMS1117-3.3 AMS1117-3.3 SOT223
C1-C2 C 10u 0805
@signal
R1-R3 R 10k 0603
D1 LED red 0603
U2 Amplifier_Operational:LM358 LM358 SOIC8
C3 C 100n 0402
+5V: J1.1 U1.VI C1.1
+3V3: U1.VO C2.1 R1.1 R3.1 U2.V+ C3.1
GND: J1.2 U1.GND C1.2 C2.2 R2.2 D1.K U2.V- C3.2
DIV: R1.2 R2.1 U2.3
OUT: U2.1 U2.2
LED_A: R3.2 D1.A
NC: U2.5 U2.6 U2.7
intent {"rails": {"+3V3": {"nom": 3.3, "max_a": 0.8}}}
"""


def _partition(netlist: dict) -> set[frozenset]:
    return {frozenset(n["pins"]) for n in netlist["nets"] if len(n["pins"]) > 1}


def _expected(text: str) -> set[frozenset]:
    res, errs = ND.check(ND.parse(text))
    assert not errs, errs
    return {frozenset(ps) for ps in res["nets"].values()}


def _gen_split(rng):
    """The same circuit flat, on two sheets, or with the parts shuffled across three sheets."""
    lines = [ln for ln in BASE.strip().splitlines() if not ln.startswith("@")]
    parts = [ln for ln in lines if ln and ":" not in ln.split()[0] and not ln.startswith("intent")]
    rest = [ln for ln in lines if ln not in parts]
    mode = rng.choice(["flat", "base", "shuffle"])
    if mode == "base":
        return {"text": BASE, "mode": mode}
    if mode == "flat":
        return {"text": "\n".join(parts + rest), "mode": mode}
    rng.shuffle(parts)
    out = []
    for ln in parts:
        out += [f"@s{rng.randrange(3)}", ln]
    return {"text": "\n".join(out + rest), "mode": mode}


def test_round_trip_any_sheet_split(work):
    """Catches: a cross-sheet net that never gets its global label (net splits in two), a pin name
    resolved to the wrong number, a lost part or unit, a footprint alias left unexpanded."""
    n = [0]

    def f(case):
        n[0] += 1
        out = ND.design_from_netlist(str(Path(work) / f"d{n[0]}"), "t", case["text"], pcb=True)
        return out, get_netlist(out["sch"])

    def holds(case, res):
        out, nl = res
        assert out["ok"] == 1 and out["erc"]["e"] == 0, out
        assert _partition(nl) == _expected(case["text"]), \
            f"nets differ: extra {_partition(nl) - _expected(case['text'])}"
        fps = {c["ref"]: c["footprint"] for c in nl["components"]}
        assert fps["C3"] == "Capacitor_SMD:C_0402_1005Metric" and fps["U1"].endswith("SOT-223-3_TabPin2"), fps
        assert len(fps) == 10, sorted(fps)
        assert out["pcb"]["added"] == 10, out["pcb"]

    P.postcondition(f, _gen_split, holds, seeds=range(4))


def test_text_and_dict_forms_agree():
    """Catches: the two input forms disagreeing (ranges, '~' shorthand, sheets lost in one)."""
    text = "R1-R2 R 1k 0603\nC1 C 1u 0603\nA~B: R1 R2\nB: C1.1\nA: C1.2\n"
    d = {"parts": {"R1": ["R", "1k", "0603", "main"], "R2": ["R", "1k", "0603"], "C1": ["C", "1u", "0603"]},
         "nets": {"A": ["R1.1", "R2.1", "C1.2"], "B": ["R1.2", "R2.2", "C1.1"]}}
    a, b = ND.check(ND.parse(text)), ND.check(ND.parse(d))
    assert a[1] == b[1] == []
    assert {k: sorted(v) for k, v in a[0]["nets"].items()} == {k: sorted(v) for k, v in b[0]["nets"].items()}
    assert a[0]["parts"] == b[0]["parts"]


BREAKS = [  # (edit to BASE, words the error must contain)
    (lambda t: t.replace("U1.VI", "U1.VIN_X"), ["U1", "VIN_X"]),
    (lambda t: t.replace("DIV: R1.2", "DIV: R1.1"), ["R1.1", "+3V3", "DIV"]),
    (lambda t: t.replace("NC: U2.5 U2.6 U2.7", "NC: U2.5 U2.6"), ["U2", "unconnected", "7"]),
    (lambda t: t.replace("Amplifier_Operational:LM358", "Amplifier_Operational:LM358_NOPE"), ["U2"]),
    (lambda t: t.replace("C3 C 100n 0402", "C3 C 100n 0404"), ["C3", "0404"]),
    (lambda t: t.replace("OUT: U2.1 U2.2", "OUT: U2.1 U2.2 Q9.1"), ["Q9"]),
    (lambda t: t.replace("LED_A: R3.2 D1.A", "LED_A: R3.2 D1.A\nX: D1.A"), ["D1.2", "X"]),
]


def _gen_break(rng):
    """BASE with one to three mistakes put in."""
    picks = rng.sample(range(len(BREAKS)), rng.randint(1, 3))
    t = BASE
    for i in picks:
        t = BREAKS[i][0](t)
    return {"text": t, "picks": picks}


def test_bad_netlist_refused_with_every_error_and_no_files(work):
    """Catches: stopping at the first error (agent fixes one per round trip), a vague message
    without the ref/pin, or a half-built project left on disk."""
    def f(case):
        out = Path(work) / "bad"
        try:
            ND.design_from_netlist(str(out), "t", case["text"])
        except ValueError as e:
            return str(e), out.exists() and any(out.iterdir())
        return None, None

    def holds(case, res):
        msg, wrote = res
        assert msg is not None, "accepted a broken netlist"
        assert not wrote, "files written before validation failed"
        for i in case["picks"]:
            if i == 2 and 3 in case["picks"]:       # the pins of a symbol that isn't there are not known
                continue
            for w in BREAKS[i][1]:
                assert w in msg, f"error for break {i} lacks {w!r}: {msg}"

    P.postcondition(f, _gen_break, holds, seeds=range(12))


def test_check_only_and_nonempty_dir(work):
    """Catches: check_only writing files; overwriting an existing project."""
    out = Path(work) / "c"
    r = ND.design_from_netlist(str(out), "t", BASE, check_only=True)
    assert r == {"ok": 1, "parts": 10, "nets": 6} and not out.exists(), r
    out.mkdir()
    (out / "keep.txt").write_text("x")
    try:
        ND.design_from_netlist(str(out), "t", BASE)
    except FileExistsError:
        pass
    else:
        raise AssertionError("built into a non-empty folder")
    assert os.listdir(out) == ["keep.txt"]


def _scaffold(d: Path) -> dict:
    """What an agent makes before design_from_netlist when a part isn't in KiCad's libraries:
    create.project, then create.symbol / create.footprint in that project."""
    from kicad_mcp.lib.custom_parts import create_footprint, create_symbol
    from kicad_mcp.design.project import create_project
    create_project(str(d), "pad")
    s = create_symbol(str(d), "Stick", [{"number": "1", "name": "X"}, {"number": "2", "name": "Y"},
                                        {"number": "3", "name": "GND", "type": "power_in"}])
    f = create_footprint(str(d), "StickFP", pattern={"kind": "row", "pins": 3, "pitch_mm": 2.54,
                                                     "pad_mm": [1.7, 1.7], "drill_mm": 1.0})
    return {"parts": {"U1": [s["lib_id"], "Stick", f["footprint"]], "R1": ["R", "10k", "0603"],
                      "R2": ["R", "10k", "0603"]},
            "nets": {"X": ["U1.X", "R1.1"], "Y": ["U1.Y", "R2.1"], "GND": ["U1.GND", "R1.2", "R2.2"]}}


def _files(d: Path) -> dict:
    return {str(q.relative_to(d)): q.read_bytes() if q.is_file() else None for q in d.rglob("*")}


def test_fills_a_create_project_folder_with_its_own_library_parts(work):
    """Catches (practice run01 F4, F5): a symbol/footprint made with create.symbol/create.footprint in
    the project 'not found'; check_only passing where the build then refuses the folder; a second
    build over a finished design."""
    d = Path(work) / "pad"
    net = _scaffold(d)
    assert ND.design_from_netlist(str(d), "pad", net, check_only=True)["ok"] == 1
    out = ND.design_from_netlist(str(d), "pad", net)
    assert out["ok"] == 1 and out["erc"]["e"] == 0 and out["pcb"]["added"] == 3, out
    nl = get_netlist(out["sch"])
    assert {c["ref"]: c["footprint"] for c in nl["components"]}["U1"] == "pad_lib:StickFP"
    assert frozenset({"U1.3", "R1.2", "R2.2"}) in _partition(nl)
    snap = _files(d)
    for check_only in (True, False):     # now holds a design: both refuse it, the same way
        try:
            ND.design_from_netlist(str(d), "pad", net, check_only=check_only)
        except FileExistsError as e:
            assert "already has symbols" in str(e), e
        else:
            raise AssertionError(f"check_only={check_only} accepted a folder with a design in it")
    assert _files(d) == snap


def test_failed_build_leaves_the_folder_as_it_was(work):
    """Catches (F5): a build that fails half way leaving sheets behind, so every retry needs a new
    folder. The failure is put in at the last step (the board sync), after every sheet is written."""
    from kicad_mcp.design import sync

    def boom(*a, **k):
        raise RuntimeError("sync failed")
    real = sync.sync_pcb_from_schematic
    sync.sync_pcb_from_schematic = boom
    try:
        d = Path(work) / "pad"
        net = _scaffold(d)
        snap = _files(d)
        for where, text in ((d, net), (Path(work) / "new", BASE)):
            try:
                ND.design_from_netlist(str(where), "pad", text)
            except RuntimeError:
                pass
            else:
                raise AssertionError("the failure did not surface")
        assert _files(d) == snap, sorted(set(_files(d)) ^ set(snap))
        assert not (Path(work) / "new").exists()
    finally:
        sync.sync_pcb_from_schematic = real
    assert ND.design_from_netlist(str(d), "pad", net)["ok"] == 1     # and the retry works in place


def test_stacked_same_name_pins_count_as_one(work):
    """Catches (F12(2)): demanding every hidden pin stacked under USB-C's VBUS/GND be listed. KiCad
    joins pins stacked at one position, so wiring A4 wires A9/B4/B9: the built netlist must show them."""
    t = """J1 Connector:USB_C_Receptacle_USB2.0_16P USB Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal
R1-R2 R 5.1k 0603
C1 C 10u 0805
VBUS: J1.A4 C1.1
GND: J1.A1 J1.SH R1.2 R2.2 C1.2
CC1: J1.CC1 R1.1
CC2: J1.CC2 R2.1
NC: J1.D+ J1.D- J1.SBU1 J1.SBU2
"""
    out = ND.design_from_netlist(str(Path(work) / "u"), "u", t, pcb=False)
    nets = {n["name"].lstrip("/"): set(n["pins"]) for n in get_netlist(out["sch"])["nets"]}
    assert {"J1.A4", "J1.A9", "J1.B4", "J1.B9", "C1.1"} <= nets["VBUS"], nets["VBUS"]
    assert {"J1.A1", "J1.A12", "J1.B1", "J1.B12"} <= nets["GND"], nets["GND"]
    _, errs = ND.check(ND.parse(t.replace("NC: J1.D+", "FOO: J1.A9 J1.D+")))
    assert "J1.A9 on VBUS and FOO" in errs, errs     # a stacked pin can't go to another net


def test_rail_names_with_no_power_symbol_become_net_labels(work):
    """Catches: a net named like a rail (VIN, VBAT, VSYS, +5V_USB) that KiCad's power library has no
    symbol for. It was sent to the power-symbol path and the build died with "'VIN' is not a power
    symbol" after check_only had passed; it must build as an ordinary labelled net, pins intact."""
    text = ("J1 Connector:Conn_01x02_Pin Conn_01x02 Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical\n"
            "U1 Regulator_Linear:AMS1117-3.3 AMS1117-3.3 SOT223\n"
            "C1-C3 C 10u 0805\nR1-R2 R 1k 0603\n"
            "VIN: J1.1 U1.VI C1.1\nVIN~+5V_USB: R1\n+5V_USB~VBAT: R2\nVBAT~GND: C2\n"
            "+3V3: U1.VO C3.1\nGND: J1.2 U1.GND C1.2 C3.2\n")
    assert ND.design_from_netlist(str(Path(work) / "chk"), "t", text, check_only=True)["ok"] == 1
    out = ND.design_from_netlist(str(Path(work) / "rails"), "t", text, pcb=False)
    assert out["ok"] == 1 and out["erc"]["e"] == 0, out
    nl = get_netlist(out["sch"])
    by = {n["name"].lstrip("/"): set(n["pins"]) for n in nl["nets"]}
    assert by.get("VIN") == {"J1.1", "U1.3", "C1.1", "R1.1"}, by
    assert by.get("VBAT") == {"R2.2", "C2.1"} and by.get("+5V_USB") == {"R1.2", "R2.1"}, by
    assert {"J1.2", "U1.1", "C1.2"} <= by.get("GND", set()), by
