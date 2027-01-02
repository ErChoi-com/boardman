"""The placement file puts each part where its pads are, at every angle and on both sides, and says what it turned.

Found on NodeX: a 2x05 header was placed 2.62 mm from the middle of its pads. The community table's offset is
meant for the footprint's origin and one turn of the part; it was added to the middle of the pads and turned.
Solder jumpers marked "exclude from position files" were ordered and placed too.

The judge is KiCad's own position export (each part's origin and angle) with the pads read from the library file.
"""
from __future__ import annotations

import csv
import math
import re
import shutil
import subprocess
from pathlib import Path

import pcbnew
import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.output import fab as F
from kicad_mcp.app import FOOTPRINT_DIR, KICAD_CLI, load, load_footprint, save
from kicad_mcp.pcb.board import set_board_outline
from kicad_mcp.design.project import create_project

HEADER = "Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical"      # pin 1 is its origin
LOPSIDED = "Package_TO_SOT_SMD:SOT-23"                                       # its pads are no rectangle
WAIVE = [c for c in F.CHECKS if c != "zones"]


def _call(tool, *a, **k):
    return getattr(tool, "fn", tool)(*a, **k)


def _put(b, lib_id, ref, x, y, angle=0.0, bottom=False, fields=()):
    fp = load_footprint(lib_id)
    fp.SetReference(ref)
    b.Add(fp)
    fp.SetPosition(pcbnew.VECTOR2I_MM(x, y))
    if bottom:
        fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
    fp.SetOrientationDegrees(angle)
    for k, v in fields:
        fp.SetField(k, v)
    return fp


def _board(work, name="b"):
    pcb = create_project(str(work / name), name)["board"]
    set_board_outline(pcb, 0, 0, 100, 100)
    return pcb


def _rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return {r["Designator"]: r for r in csv.DictReader(f)}


def _origins(pcb, work):
    """{ref: (x, y up, angle, side)} from kicad-cli."""
    out = work / "pos.csv"
    r = subprocess.run([str(KICAD_CLI), "pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both",
                        "-o", str(out), pcb], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    with open(out, newline="", encoding="utf-8") as f:
        return {r["Ref"]: (float(r["PosX"]), float(r["PosY"]), float(r["Rot"]), r["Side"]) for r in csv.DictReader(f)}


def _drawn_middle(lib_id):
    """The middle of the pads in the library file itself, x right and y down."""
    lib, name = lib_id.split(":")
    text = (FOOTPRINT_DIR / f"{lib}.pretty" / f"{name}.kicad_mod").read_text(encoding="utf-8")
    at = [(float(x), float(y)) for x, y in re.findall(r'\(pad "[^"]+" \w+ \w+\s*\(at (\S+) ([^\s)]+)', text)]
    assert len(at) in (3, 10), at
    return tuple((min(v) + max(v)) / 2 for v in zip(*at))


def _expected(origin, drawn, more=(0.0, 0.0)):
    """Where a point of the part is, seen from the top with Y up. KiCad turns parts counter-clockwise, and a part on
    the bottom has its library's Y mirrored first."""
    x0, y0, angle, side = origin
    dx, up = drawn[0] + more[0], -(drawn[1] + more[1])
    if side == "bottom":
        up = -up
    a = math.radians(angle)
    return x0 + dx * math.cos(a) - up * math.sin(a), y0 + dx * math.sin(a) + up * math.cos(a)


@pytest.mark.parametrize("lib_id", [HEADER, LOPSIDED])
def test_every_part_is_at_the_middle_of_its_pads(work, lib_id):
    """Eight angles on both sides; with a position field too. Catches: the table's offset added again, the pads' middle
    taken along the board's axes at 30 or 45 degrees, and a field that doesn't turn or mirror with the part."""
    pcb = _board(work)
    b = load(pcb)
    angles = (0, 30, 45, 90, 135, 180, 270, 290)
    for i, a in enumerate(angles):
        for j, bottom in enumerate((False, True)):
            _put(b, lib_id, f"J{i}{j}", 8 + 11 * i, 20 + 20 * j, a, bottom)
            _put(b, lib_id, f"K{i}{j}", 8 + 11 * i, 60 + 20 * j, a, bottom, [("JLC Position Offset", "1.5, 0.25")])
    save(b, pcb)
    res = _call(F.fab_package, pcb, waive=WAIVE)
    assert res["ok"], res
    rows, origins, drawn = _rows(res["cpl"]), _origins(pcb, work), _drawn_middle(lib_id)
    assert set(rows) == set(origins) and len(rows) == 4 * len(angles)
    turned = {x["ref"]: x["by"] for x in res["rotation_corrections"]}
    for ref, row in rows.items():
        want = _expected(origins[ref], drawn, (1.5, 0.25) if ref[0] == "K" else (0.0, 0.0))
        got = float(row["Mid X"]), float(row["Mid Y"])
        assert math.dist(want, got) < 0.002, (ref, origins[ref], want, got)
        assert row["Layer"].lower() == origins[ref][3], (ref, row, origins[ref])
        base = 180 - origins[ref][2] if origins[ref][3] == "bottom" else origins[ref][2]
        assert (float(row["Rotation"]) - base - turned[ref]) % 360 in (pytest.approx(0, abs=0.01), pytest.approx(360, abs=0.01)), ref


def test_the_middle_is_that_of_the_copper_not_of_the_pads_centres(work):
    """A SOT-89's wide middle pad reaches far to one side of its own centre. The judge is the box of the copper KiCad
    plots with the part turned straight. Catches: the part placed 1.6 mm off."""
    pcb = _board(work)
    b = load(pcb)
    libs = ("Package_TO_SOT_SMD:SOT-89-3", "Diode_SMD:D_PowerDI-5", "Package_TO_SOT_SMD:TO-252-2")
    for i, lib_id in enumerate(libs):
        for j, (a, bottom) in enumerate(((0, False), (45, False), (90, True), (200, True))):
            _put(b, lib_id, f"Q{i}{j}", 15 + 22 * j, 15 + 25 * i, a, bottom)
    save(b, pcb)
    rows, origins = _rows(_call(F.fab_package, pcb, waive=WAIVE)["cpl"]), _origins(pcb, work)
    for i, lib_id in enumerate(libs):
        poly = pcbnew.SHAPE_POLY_SET()
        load_footprint(lib_id).TransformPadsToPolySet(poly, pcbnew.F_Cu, 0, 1000, pcbnew.ERROR_INSIDE)
        c = poly.BBox()
        drawn = ((c.GetLeft() + c.GetRight()) / 2e6, (c.GetTop() + c.GetBottom()) / 2e6)
        for j in range(4):
            row = rows[f"Q{i}{j}"]
            want = _expected(origins[f"Q{i}{j}"], drawn)
            assert math.dist(want, (float(row["Mid X"]), float(row["Mid Y"]))) < 0.01, (lib_id, j, row, want)


def test_a_rotation_field_leaves_the_rules_offset_alone(work):
    """Catches: a part with its own angle losing the position its project rule gives; 'nan' written as an angle."""
    pcb = _board(work)
    (work / "b" / "jlc_rotations.json").write_text('{"rules": [{"pattern": "^SOT-23$", "rotation": 180, "offset": [1, 0]}]}', encoding="utf-8")
    b = load(pcb)
    for i, v in enumerate((None, "0", "nan", "inf")):
        _put(b, LOPSIDED, f"Q{i}", 20 + 10 * i, 20, fields=[("JLC Rotation Offset", v)] if v else ())
    save(b, pcb)
    res = _call(F.fab_package, pcb, waive=WAIVE)
    rows = _rows(res["cpl"])
    assert [round(float(rows[f"Q{i}"]["Mid X"]) - float(rows["Q0"]["Mid X"]), 3) for i in range(4)] == [0, 10, 20, 30], rows
    assert [rows[f"Q{i}"]["Rotation"] for i in range(4)] == ["180", "0", "180", "180"], rows
    assert {n.split(":")[0] for n in res["notes"] if "not used" in n} == {"Q2", "Q3"}, res["notes"]


def test_a_project_rule_offset_is_measured_from_the_pads(work):
    pcb = _board(work)
    (work / "b" / "jlc_rotations.json").write_text('{"rules": [{"pattern": "^SOT-23$", "rotation": 0, "offset": [1, 0]}]}', encoding="utf-8")
    b = load(pcb)
    _put(b, LOPSIDED, "Q1", 20, 20, 90)
    save(b, pcb)
    res = _call(F.fab_package, pcb, waive=WAIVE)
    row = _rows(res["cpl"])["Q1"]
    want = _expected(_origins(pcb, work)["Q1"], _drawn_middle(LOPSIDED), (1, 0))
    assert math.dist(want, (float(row["Mid X"]), float(row["Mid Y"]))) < 0.002, (row, want)


def test_what_is_not_placed_is_named_with_its_reason(work):
    """Catches: a solder jumper bought and placed, a part 'excluded from position files' placed, or one dropped in silence."""
    pcb = _board(work)
    b = load(pcb)
    for i, (lib_id, ref) in enumerate((("Resistor_SMD:R_0603_1608Metric", "R1"), ("Resistor_SMD:R_0603_1608Metric", "R2"),
                                       ("Resistor_SMD:R_0603_1608Metric", "R3"), ("Resistor_SMD:R_0603_1608Metric", "R4"),
                                       ("Jumper:SolderJumper-2_P1.3mm_Open_RoundedPad1.0x1.5mm", "JP1"),
                                       ("MountingHole:MountingHole_3.2mm_M3", "H1"))):
        fp = _put(b, lib_id, ref, 10 + 12 * i, 20)
        if ref == "R2":
            fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_EXCLUDE_FROM_POS_FILES)
        if ref == "R3":
            fp.SetDNP(True)
        if ref == "R4":
            fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_EXCLUDE_FROM_BOM)
        if ref == "JP1":        # as KiCad's own library has it, and with nothing marked
            fp.SetAttributes(0)
    save(b, pcb)
    res = _call(F.fab_package, pcb, waive=WAIVE)
    with open(res["bom"], newline="", encoding="utf-8") as f:
        bom = {r for row in csv.DictReader(f) for r in row["Designator"].split(",")}
    assert bom == {"R1", "R2"} and set(_rows(res["cpl"])) == {"R1"}
    why = {r: x["why"] for x in res["left_out"] for r in x["refs"]}
    assert set(why) == {"R2", "R3", "R4", "JP1", "H1"}, why
    assert "position files" in why["R2"] and "in the BOM" in why["R2"] and "by hand" in why["R2"] and "do not populate" in why["R3"] and "bill of materials" in why["R4"] and "copper or a hole" in why["JP1"]
    sheet = (work / "b" / "fab" / "jlcpcb" / F.PLACEMENT_NOTE).read_text(encoding="utf-8")
    assert all(re.search(rf"^[^:]*\b{r}\b[^:]*: ", sheet, re.M) for r in why), sheet


def test_the_package_says_how_each_part_was_turned(work):
    pcb = _board(work)
    b = load(pcb)
    _put(b, HEADER, "J2", 20, 20, 90)
    _put(b, "Resistor_SMD:R_0603_1608Metric", "R1", 40, 20, 180, True)
    _put(b, LOPSIDED, "Q1", 60, 20, 0, fields=[("JLC Rotation Offset", "45")])
    _put(b, "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", "J1", 20, 50)
    save(b, pcb)
    res = _call(F.fab_package, pcb, waive=WAIVE)
    lines = {ln.split()[0]: ln for ln in (work / "b" / "fab" / "jlcpcb" / F.PLACEMENT_NOTE).read_text(encoding="utf-8").splitlines() if ln}
    rows = _rows(res["cpl"])
    for ref, kicad, by, why in (("J2", "90", "+90", "PinHeader_2x05"), ("R1", "180", None, ""), ("Q1", "0", "+45", "own rotation field"),
                                ("J1", "0", None, "CHECK IN THE FAB'S PREVIEW")):
        cells = lines[ref].split()
        assert cells[4] == kicad and float(cells[5]) == float(rows[ref]["Rotation"]) and why in lines[ref], lines[ref]
        assert (cells[6] == by) if by else ("+" not in lines[ref]), lines[ref]
    assert any(n.startswith("J1: to be checked") for n in res["notes"]) and any(F.PLACEMENT_NOTE in n for n in res["notes"]), res["notes"]


def test_the_sheet_says_where_a_socket_opens(work):
    """The judge is the footprint's own pads: the opening is on the side away from the row of signal pads."""
    pcb = _board(work)
    b = load(pcb)
    want = {}
    for i, (part, a, bottom) in enumerate((part, a, bottom) for part in ("HRO_TYPE-C-31-M-12", "XKB_U262-16XN-4BVC11")
                                          for a in (0, 90, 135, 180, 270) for bottom in (False, True)):
        fp = _put(b, f"Connector_USB:USB_C_Receptacle_{part}", f"J{i}", 12 + 18 * (i % 5), 12 + 22 * (i // 5), a, bottom)
        at = {p.GetNumber(): p.GetPosition() for p in fp.Pads()}
        sh = [p.GetPosition() for p in fp.Pads() if p.GetNumber() in ("SH", "S1")]
        x = sum(p.x for p in sh) / len(sh) - (at["A5"].x + at["B5"].x) / 2
        y = sum(p.y for p in sh) / len(sh) - (at["A5"].y + at["B5"].y) / 2
        far = max(abs(x), abs(y)) / 2
        want[f"J{i}"] = " ".join(w for w in ("bottom" if y > far else "top" if y < -far else "",
                                             "right" if x > far else "left" if x < -far else "") if w)
    save(b, pcb)
    _call(F.fab_package, pcb, waive=WAIVE)
    lines = {ln.split()[0]: ln for ln in (work / "b" / "fab" / "jlcpcb" / F.PLACEMENT_NOTE).read_text(encoding="utf-8").splitlines() if ln}
    said = {ref: re.search(r"opening must face the ([a-z ]+) of the board", lines[ref])[1] for ref in want}
    assert said == want and len(set(want.values())) >= 6, (said, want)


def test_a_field_answers_only_what_it_is_about(work):
    """Catches: a position field silencing the doubt about the angle and the reverse, 'rotation 0' read as no field,
    and a field that can't be read ignored without a word."""
    pcb = _board(work)
    b = load(pcb)
    hro, xkb = "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", "Connector_USB:USB_C_Receptacle_XKB_U262-16XN-4BVC11"
    pos, rot = "JLC Position Offset", "JLC Rotation Offset"
    for i, (lib_id, fields) in enumerate(((hro, [(pos, "0, 0")]), (xkb, [(rot, "0")]), (hro, [(rot, "0")]), (xkb, [(pos, "0, 1.44mm")]),
                                          (LOPSIDED, [(pos, "1.5 left")]), (LOPSIDED, [(rot, "quarter")]), (LOPSIDED, [(rot, "90deg")]))):
        _put(b, lib_id, f"J{i}", 15 + 20 * (i % 4), 20 + 30 * (i // 4), fields=fields)
    save(b, pcb)
    res = _call(F.fab_package, pcb, waive=WAIVE)
    said = {n.split(":")[0]: n for n in res["notes"] if "to be checked" in n}
    assert set(said) == {"J0", "J1", "J4", "J5"}, said
    assert ": angle: " in said["J0"] and ": position: " in said["J1"] and "1.5 left" in said["J4"] and "quarter" in said["J5"], said
    assert {x["ref"]: x["by"] for x in res["rotation_corrections"]}["J6"] == 90


def _poured(work, layers=(pcbnew.F_Cu,)):
    """A ground area over the board on `layers`, with a resistor in it, filled and saved."""
    from kicad_mcp.pcb.routing import fill_zones
    pcb = _board(work, "z")
    b = load(pcb)
    net = pcbnew.NETINFO_ITEM(b, "GND")
    b.Add(net)
    _put(b, "Resistor_SMD:R_0603_1608Metric", "R1", 30, 30)
    z = pcbnew.ZONE(b)
    ls = pcbnew.LSET()
    for layer in layers:
        ls.AddLayer(layer)
    z.SetLayerSet(ls)
    z.SetNet(net)
    o = z.Outline()
    o.NewOutline()
    for x, y in ((5, 5), (95, 5), (95, 95), (5, 95)):
        o.Append(pcbnew.VECTOR2I_MM(x, y))
    b.Add(z)
    save(b, pcb)
    _call(fill_zones, pcb)
    return pcb


def test_an_old_copper_fill_is_not_ordered(work):
    """Catches: Gerbers made from copper areas filled before the last move, or never; and a fresh fill refused."""
    pcb = _poured(work)
    before = Path(pcb).read_bytes()
    res = _call(F.fab_package, pcb, waive=WAIVE)
    assert res["ok"] and res["checks"]["zones"]["passed"] is True, res
    assert Path(pcb).read_bytes() == before, "the check changed the board"
    b = load(pcb)
    b.FindFootprintByReference("R1").SetPosition(pcbnew.VECTOR2I_MM(60, 60))
    b.Save(pcb)
    res = _call(F.fab_package, pcb, waive=WAIVE)
    assert [x["code"] for x in res["blocked_by"]] == ["zones"] and "GND on F.Cu" in res["blocked_by"][0]["why"], res
    b = load(pcb)
    for z in b.Zones():
        z.UnFill()
    b.Save(pcb)
    res = _call(F.fab_package, pcb, waive=WAIVE)
    assert [x["code"] for x in res["blocked_by"]] == ["zones"], res


def test_teardrops_and_zones_of_one_uuid_are_compared_too(work):
    """Catches: the order stopped by a crash on a board with teardrops (their UUIDs are not in the file), and an old
    fill missed because another zone has the same UUID, as on boards from older versions of KiCad."""
    pcb = _poured(work)
    text = Path(pcb).read_text(encoding="utf-8")
    start = text.index("(zone")
    depth, end = 0, start
    while not end or depth or end == start:
        depth += {"(": 1, ")": -1}.get(text[end], 0)
        end += 1
    zone = text[start:end]
    assert zone.count("(uuid") == 1
    no_uuid = re.sub(r'\s*\(uuid "[^"]*"\)', "", zone)
    Path(pcb).write_text(text[:start] + no_uuid + text[end:], encoding="utf-8")     # as KiCad writes a teardrop
    assert F._outdated_zones(pcb) == []
    empty = re.sub(r"\(filled_polygon.*", ")", zone.replace('"F.Cu"', '"B.Cu"'), flags=re.S)
    for first, second in ((zone, empty), (empty, zone)):        # one UUID, and only the area on F.Cu is filled
        Path(pcb).write_text(text[:start] + first + "\n\t" + second + text[end:], encoding="utf-8")
        assert [x.split(" (")[0] for x in F._outdated_zones(pcb)] == ["GND on B.Cu"]


def test_a_small_change_a_second_layer_and_a_new_rule_make_a_fill_old(work):
    """Catches: only an area's first layer compared, a real gap taken for noise, and the refill made without the
    project's own clearances and rules."""
    pcb = _poured(work, (pcbnew.F_Cu, pcbnew.B_Cu))
    fresh = Path(pcb).read_bytes()
    assert F._outdated_zones(pcb) == []

    def old(change):
        Path(pcb).write_bytes(fresh)
        b = load(pcb)
        change(b)
        b.Save(pcb)
        return [x.split(" (")[0] for x in F._outdated_zones(pcb)]

    def via(b):         # on the back only
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(pcbnew.VECTOR2I_MM(60, 60))
        t.SetEnd(pcbnew.VECTOR2I_MM(70, 60))
        t.SetWidth(pcbnew.FromMM(0.3))
        t.SetLayer(pcbnew.B_Cu)
        b.Add(t)
    assert old(via) == ["GND on B.Cu"]
    assert old(lambda b: b.FindFootprintByReference("R1").Move(pcbnew.VECTOR2I_MM(0.05, 0))) == ["GND on F.Cu"]
    Path(pcb).write_bytes(fresh)
    dru = Path(pcb).with_suffix(".kicad_dru")
    dru.write_text("(version 1)\n(rule wide (condition \"A.Type == 'Zone'\") (constraint clearance (min 1mm)))\n", encoding="utf-8")
    assert [x.split(" (")[0] for x in F._outdated_zones(pcb)] == ["GND on F.Cu"]


R0603 = "Resistor_SMD:R_0603_1608Metric"


def test_what_was_changed_by_hand_on_the_board_alone_is_told(work):
    """Random parts at any angle and on both sides, each with at most one thing changed on the board: a mask opening or the paste taken off a pad, a pad made
    smaller, the part taken out of the placement file. Catches: any of them in the order without a word; a part told that was only turned, put on the
    other side, left unfitted, or drawn so in the library."""
    from quality import properties as P
    from kicad_mcp.sch import schematic as SC
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    p = create_project(str(work / "h"), "h")
    kinds = {"R1": ("Device:R", R0603), "R2": ("Device:R", R0603), "Q1": ("Transistor_BJT:MMBT3904", LOPSIDED), "J1": ("Connector_Generic:Conn_02x05_Odd_Even", HEADER)}
    for i, (ref, (sym, fp)) in enumerate(kinds.items()):
        SC.add_symbol(p["schematic"], sym, 50.8 + 50.8 * i, 50.8, ref=ref, footprint=fp)
    sync_pcb_from_schematic(p["schematic"])
    told = {"mask": "no solder mask opening on pad 1", "paste": "no solder paste on pad 1", "small": "smaller pads", "unplaced": "on the board alone", "dnp": None, "": None}

    def gen(rng):
        return {ref: (rng.choice([0, 30, 90, 137.5, 270]), rng.random() < 0.5, rng.choice([k for k in told if k != "paste" or ref != "J1"])) for ref in kinds}

    def run(c):
        path = str(work / "h" / "case.kicad_pcb")
        shutil.copy2(p["board"], path)
        b = load(path)
        for fp in b.GetFootprints():
            angle, flipped, what = c[fp.GetReference()]
            if flipped:
                fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
            fp.SetOrientationDegrees(angle)
            pad = fp.FindPadByNumber("1")
            if what in ("mask", "paste"):
                ls = pad.GetLayerSet()
                for layer in (pcbnew.F_Mask, pcbnew.B_Mask) if what == "mask" else (pcbnew.F_Paste, pcbnew.B_Paste):
                    ls.RemoveLayer(layer)
                pad.SetLayerSet(ls)
            elif what == "small":
                pad.SetSize(pcbnew.VECTOR2I(pad.GetSizeX() - 50000, pad.GetSizeY()))
            elif what == "unplaced":
                fp.SetExcludedFromPosFiles(True)
            fp.SetDNP(what == "dnp")
        save(b, path)
        return F.changed_by_hand(load(path), Path(p["schematic"]), work / "h")

    def holds(c, out):
        want = {ref: told[what] for ref, (_, _, what) in c.items() if told[what]}
        assert len(out) == len(want) and all(any(x.startswith(f"{ref} ") and text in x for x in out) for ref, text in want.items()), (c, out)
    P.postcondition(run, gen, holds, seeds=range(40))
    b = load(p["board"])
    b.FindFootprintByReference("R1").SetExcludedFromPosFiles(True)
    save(b, p["board"])
    got = F.fab_package(p["board"], waive=["all"])
    assert [x.split()[0] for x in got["changed_by_hand"]] == ["R1"] and any("changed on the board alone" in n for n in got["notes"]), got


def test_a_drc_error_excluded_in_kicad_is_accepted_and_told(work):
    """Two parts one on the other, excluded as KiCad's window does it. Catches: the order refused all the same, or given without a word of it."""
    from kicad_mcp.pcb.pcb_more import exclude_drc_violations
    pcb = _board(work)
    b = load(pcb)
    for i, ref in enumerate(("R1", "R2")):
        _put(b, R0603, ref, 50, 50 + 1.3 * i)
    save(b, pcb)
    waive = [c for c in F.CHECKS if c != "drc"]
    assert [x["code"] for x in F.fab_package(pcb, waive=waive)["blocked_by"]] == ["drc"]
    assert exclude_drc_violations(pcb, types=["courtyards_overlap"])["excluded"] == 1
    got = F.fab_package(pcb, waive=waive)
    assert got["ok"] is True and any(a["code"] == "drc" and "excluded in KiCad" in a["why"] for a in got["accepted"]), got
