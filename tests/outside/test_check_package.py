"""The outside package check passes good packages and catches every planted fault.

check_package.py and faults.py import nothing from the project. Only this file does, to have fab_package make the
packages under test. The faults are planted in the gamepad example's package: it is in the repository, already
routed, and has diodes, ground areas and slots.
"""
from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (HERE, HERE.parent, ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import check_package as cp  # noqa: E402
import faults  # noqa: E402

GAMEPAD = ROOT / "examples" / "gamepad-two-stick" / "board"
NODEX = ROOT / "examples" / "NodeX-F407" / "NodeX-F407"


def cli() -> str:
    from kicad_mcp.app import KICAD_CLI
    found = str(KICAD_CLI) if Path(KICAD_CLI).is_file() else shutil.which("kicad-cli")
    assert found, "kicad-cli is not installed or not on PATH: see the README's setup section"
    return found


def states(r):
    return {c["id"]: c["status"] for c in r["checks"]}


def problems(r):
    return [f"{c['id']}: {p}" for c in r["checks"] for p in c["problems"] + c["not_checked"]]


def only_turns_open(r, refs):
    """Nothing failed, and the only thing left to a person is the turns the package adds, for just these parts."""
    s = states(r)
    assert {k: v for k, v in s.items() if v != "passed"} == ({"turns": "not checked"} if refs else {}), problems(r)
    text = " ".join(p for c in r["checks"] for p in c["not_checked"])
    assert all(ref in text for ref in refs) and text.count("changed by") == len(refs), text


@pytest.fixture(scope="module")
def gamepad(tmp_path_factory):
    """The gamepad example packaged by fab_package, KiCad's exports of it, and the check's result."""
    from kicad_mcp.fab import fab_package
    d = tmp_path_factory.mktemp("gamepad") / "board"
    shutil.copytree(GAMEPAD, d, ignore=shutil.ignore_patterns("3dmodels"))
    r = fab_package(str(d / "gamepad.kicad_pcb"), waive=["unsourced"])   # its joystick footprint names no datasheet
    assert r["ok"], r
    ref = cp.Reference(d, cli())
    try:
        yield {"dir": Path(r["dir"]), "ref": ref, "result": cp.check(r["dir"], ref), "facts": faults.Facts(ref)}
    finally:
        ref.close()


# ---------------------------------------------------------------- independence

def test_the_checker_uses_nothing_of_the_project():
    allowed = {"gerbonara", "shapely", "check_package"} | set(sys.stdlib_module_names)
    for f in ("check_package.py", "faults.py"):
        tree = ast.parse((HERE / f).read_text(encoding="utf-8"))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
                {(n.module or ".").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert names <= allowed, f"{f} imports {names - allowed}"


# ---------------------------------------------------------------- good packages

def test_gamepad_package_passes(gamepad):
    only_turns_open(gamepad["result"], ["Q1", "U1", "U2", "U3"])


def test_gamepad_passes_once_a_person_accepted_the_turns(gamepad):
    r = cp.check(gamepad["dir"], gamepad["ref"], turns=gamepad["result"]["turns"])
    assert r["verdict"] == "passed", problems(r)


def test_sensenode_package_passes():
    import test_board_e2e as e2e   # built once per run, shared with that file's tests
    e2e._routed()
    r = e2e._package(e2e._project()["pcb"])
    assert r["ok"], r
    got = cp.check(r["dir"], e2e._project()["dir"], cli=cli())
    only_turns_open(got, [c["ref"] for c in r["rotation_corrections"]])


def demo(name):
    places = [Path("/usr/share/kicad/demos"), *(p / "share/kicad/demos" for p in Path(cli()).resolve().parents)]
    found = next((p / name for p in places if (p / name / f"{name}.kicad_pcb").is_file()), None)
    return found or pytest.skip("KiCad's demos are not installed (Ubuntu: kicad-demos)")


def exported_by_kicad(project, out, inner=(), sides=("both",)):
    """A package made by kicad-cli alone, with nothing of ours in it."""
    k, pcb, sch = cli(), str(project / f"{project.name}.kicad_pcb"), str(project / f"{project.name}.kicad_sch")
    (out / "gerbers").mkdir(parents=True)
    layers = ",".join(["F.Cu", *inner, "B.Cu", "F.Mask", "B.Mask", "F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "Edge.Cuts"])
    for a in (["pcb", "export", "gerbers", "--check-zones", "-l", layers, "-o", f"{out / 'gerbers'}/", pcb],
              ["pcb", "export", "drill", "--excellon-separate-th", "-o", f"{out / 'gerbers'}/", pcb],
              *(["pcb", "export", "pos", "--format", "csv", "--units", "mm", "--exclude-dnp", "--side", s,
                 "-o", str(out / f"{s}-pos.csv"), pcb] for s in sides),
              ["sch", "export", "bom", "--exclude-dnp", "--fields", "Reference,Value,Footprint,LCSC,QUANTITY",
               "--labels", "Refs,Value,Footprint,LCSC,Qty", "--group-by", "Value,Footprint", "-o", str(out / "bom.csv"), sch]):
        subprocess.run([k, *a], check=True, capture_output=True)
    with zipfile.ZipFile(out / "board.zip", "w") as z:
        for f in (out / "gerbers").iterdir():
            z.write(f, f.name)
    return out


def test_a_4_layer_kicad_demo_exported_by_kicad_alone_passes(tmp_path):
    """KiCad's 'video' demo: 4 layers, 189 parts on both sides, with a position file for each side."""
    project = demo("video")
    out = exported_by_kicad(project, tmp_path / "package", ("In1.Cu", "In2.Cu"), ("front", "back"))
    r = cp.check(out, project, cli=cli(), bottom_turns="kicad")
    assert r["verdict"] == "passed", problems(r)


def test_a_kicad_demo_with_pads_beside_their_holes_passes(tmp_path):
    """'complex_hierarchy': its transistors' copper lies off the hole, and its net names have small letters."""
    project = demo("complex_hierarchy")
    r = cp.check(exported_by_kicad(project, tmp_path / "package"), project, cli=cli())
    assert r["verdict"] == "passed", problems(r)


def test_nodex_package_fails_only_where_it_is_wrong():
    """The package in examples/ has two real faults, both named; everything else about it is right. When a new
    package without them is committed, this becomes a plain pass."""
    r = cp.check(NODEX / "fab" / "jlcpcb", NODEX, cli=cli())
    assert {k for k, v in states(r).items() if v != "passed"} == {"positions", "turns"}, problems(r)
    said = [p for c in r["checks"] for p in c["problems"]]
    assert len(said) == 3 and any(p.startswith("J2 is at ") for p in said), said
    assert {p.split()[0] for p in said if "KiCad does not place it" in p} == {"JP1", "JP2"}, said


# ---------------------------------------------------------------- planted faults

INNER = ["missing_inner", "swapped_inner"]   # need a board with inner layers


@pytest.mark.parametrize("name", [n for n in faults.FAULTS if n not in INNER])
def test_planted_fault_is_caught_and_named(gamepad, name, tmp_path):
    try:
        r, got = faults.plant(name, gamepad["dir"], gamepad["facts"], tmp_path, cli(), gamepad["result"]["turns"])
    except faults.NoRoom as e:
        pytest.fail(f"could not plant it in the gamepad board: {e}")
    assert r["verdict"] == "failed"
    for check, words, said in got:
        assert said, f"{check} says nothing like {words!r}: {problems(r)}"


@pytest.mark.parametrize("name", INNER)
def test_planted_fault_in_an_inner_layer_is_caught(name, tmp_path):
    ref = cp.Reference(NODEX, cli())
    try:
        _, got = faults.plant(name, NODEX / "fab" / "jlcpcb", faults.Facts(ref), tmp_path, cli())
    finally:
        ref.close()
    assert all(said for *_, said in got), got


def test_a_lone_diode_turned_round_is_never_a_pass(gamepad, tmp_path):
    """With no accepted list and no twin to compare with, only a person can tell: named, and not 'passed'."""
    c = faults.Case(gamepad["dir"], gamepad["ref"].pcb_path.parent, tmp_path, cli())
    lone = next(f.ref for f in gamepad["ref"].board.footprints if f.name.endswith("D_SOD-123"))
    faults._turn(c, lone)
    r = cp.check(c.dir, gamepad["ref"])
    assert states(r)["turns"] == "not checked" and r["verdict"] != "passed"
    assert any(p.startswith(f"{lone} ") and "changed by 180 degrees" in p
               for k in r["checks"] for p in k["not_checked"]), problems(r)


# ---------------------------------------------------------------- never a silent skip

def test_what_cannot_be_checked_says_why(gamepad, tmp_path):
    """Gerbers alone: the parts list, positions and turns are 'not checked' with the reason, never 'passed'."""
    for f in (gamepad["dir"] / "gerbers").iterdir():
        shutil.copy(f, tmp_path)
    r = cp.check(tmp_path, gamepad["ref"])
    assert r["verdict"] == "not checked"
    for c in r["checks"]:
        if c["id"] in ("bom", "positions", "turns"):
            assert c["status"] == "not checked" and "there is no" in c["not_checked"][0], c


def test_a_board_without_a_schematic_is_not_passed(gamepad, tmp_path):
    shutil.copy(gamepad["ref"].pcb, tmp_path / "gamepad.kicad_pcb")
    r = cp.check(gamepad["dir"], tmp_path, cli=cli())
    s = states(r)
    assert s["bom"] == s["schematic"] == s["positions"] == "not checked" and s["nets"] == "passed", problems(r)


def test_the_command_line(gamepad):
    r = subprocess.run([sys.executable, str(HERE / "check_package.py"), str(gamepad["dir"]),
                        str(gamepad["ref"].pcb_path), "--kicad-cli", cli(), "--json"], capture_output=True, text=True)
    assert r.returncode == 2, r.stderr
    assert json.loads(r.stdout)["verdict"] == "not checked"
    r = subprocess.run([sys.executable, str(HERE / "check_package.py"), "nowhere", str(gamepad["ref"].pcb_path),
                        "--kicad-cli", cli()], capture_output=True, text=True)
    assert r.returncode == 3 and "nowhere" in r.stderr


# ---------------------------------------------------------------- the drawing itself

HEAD = "%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\nG01*\nG75*\n"


def draw(body):
    return cp.read_gerber("t.gbr", (HEAD + body + "M02*\n").encode()).shape


@pytest.mark.parametrize("body, area", [
    ("%ADD10C,2*%\nD10*\nX0Y0D03*\n", 3.14159),
    ("%ADD10C,2X1*%\nD10*\nX0Y0D03*\n", 3.14159 * 0.75),                                       # a hole in the pen
    ("%ADD10O,3X1*%\nD10*\nX0Y0D03*\n", 2 + 0.785398),
    ("%AMTT*21,1,4,1,0,0,45*%\n%ADD10TT*%\nD10*\nX0Y0D03*\n", 4),                                 # a turned pad
    ("%AMTT*1,1,4,0,0*1,0,2,0,0*%\n%ADD10TT*%\nD10*\nX0Y0D03*\n", 3.14159 * 3),                   # a ring by a clear part
    ("%ADD10C,1*%\nD10*\nX0Y0D02*\nX3000000Y0D01*\n", 3 + 0.785398),
    ("%ADD10C,0.2*%\nD10*\nX1000000Y0D02*\nG03*\nX0Y1000000I-1000000J0D01*\n", 0.2 * 1.5708 + 0.0314159),   # an arc
    ("%ADD10C,0.2*%\nD10*\nX1000000Y0D02*\nG02*\nX0Y1000000I-1000000J0D01*\n", 0.2 * 4.71239 + 0.0314159),  # the long way
    ("G36*\nX0Y0D02*\nX4000000Y0D01*\nX4000000Y4000000D01*\nX0Y4000000D01*\nX0Y0D01*\nG37*\n"
     "%LPC*%\n%ADD10C,2*%\nD10*\nX2000000Y2000000D03*\n%LPD*%\n%ADD11C,1*%\nD11*\nX2000000Y2000000D03*\n",
     16 - 3.14159 + 0.785398),                                                                   # clear, then dark again
    # a filled area with a hole, cut open along a line as KiCad writes it
    ("G36*\nX0Y0D02*\nX4000000Y0D01*\nX4000000Y4000000D01*\nX0Y4000000D01*\nX0Y1000000D01*\nX1000000Y1000000D01*\n"
     "X1000000Y3000000D01*\nX3000000Y3000000D01*\nX3000000Y1000000D01*\nX1000000Y1000000D01*\nX0Y1000000D01*\nX0Y0D01*\nG37*\n", 12),
])
def test_shapes_are_drawn_to_the_gerber_specification(body, area):
    assert draw(body).area == pytest.approx(area, rel=2e-3)


def test_a_turned_pad_turns_the_right_way():
    s = draw("%AMTT*21,1,4,1,0,0,30*%\n%ADD10TT*%\nD10*\nX0Y0D03*\n")   # 30 degrees counter-clockwise
    assert s.contains(cp.Point(1.5, 0.866)) and not s.contains(cp.Point(1.5, -0.866))


@pytest.mark.parametrize("body, why", [
    ("%SRX2Y1I5J0*%\n%ADD10C,1*%\nD10*\nX0Y0D03*\n%SR*%\n", "repeated block"),
    ("%ADD10C,1*%\n%LR45*%\nD10*\nX0Y0D03*\n", "rotated"),
    ("%LMX*%\n%ADD10C,1*%\nD10*\nX0Y0D03*\n", "mirrored"),
    ("%ABD12*%\n%AB*%\n", "aperture block"),
    ("%ADD10C,1*%\nD10*\nQ12*\nX0Y0D03*\n", "Unknown statement"),
])
def test_a_file_it_cannot_read_whole_is_refused(body, why):
    with pytest.raises(cp.Unreadable, match=why):
        draw(body)


DRILL = "M48\n; FORMAT={{-:-/ absolute / metric / decimal}}\n{ff}FMAT,2\nMETRIC\n{ta}T1C0.300\n%\nG90\nG05\nT1\nX1.0Y-1.0\nM30\n"


@pytest.mark.parametrize("name, ff, ta, plated, faults_", [
    ("a-PTH.drl", "", "", True, 0),
    ("a-NPTH.drl", "", "", False, 0),
    ("a.drl", "", "", None, 0),
    ("a.drl", "; #@! TF.FileFunction,Plated,1,2,PTH\n", "", True, 0),
    ("a.drl", "; #@! TF.FileFunction,NonPlated,1,2,NPTH\n", "", False, 0),
    ("a.drl", "; #@! TF.FileFunction,MixedPlating,1,2\n", "; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill\n", False, 0),
    ("a-PTH.drl", "; #@! TF.FileFunction,NonPlated,1,2,NPTH\n", "", False, 1),
])
def test_plated_or_not_comes_from_the_name_or_the_header(name, ff, ta, plated, faults_):
    holes, bad, _ = cp.read_drill(name, DRILL.format(ff=ff, ta=ta).encode(), 2)
    assert [h.plated for h in holes] == [plated] and len(bad) == faults_


def test_a_slot_is_one_hole_with_its_length_and_direction():
    text = DRILL.format(ff="", ta="").replace("X1.0Y-1.0\n", "X1.0Y-1.0\nX2.0Y-1.0G85X2.0Y-2.5\nX5.0Y-1.0\n")
    holes, _, _ = cp.read_drill("a-PTH.drl", text.encode(), 2)
    assert [(h.x, h.y, h.d, round(h.length, 6)) for h in holes] == \
        [(1, -1, 0.3, 0.3), (2, -1.75, 0.3, 1.8), (5, -1, 0.3, 0.3)] and holes[1].angle == 90


# ---------------------------------------------------------------- the parts list and the positions

def one(package, ref, check, **kw):
    """One check alone."""
    ck = cp.Checker(cp.Package(Path(package)), ref, **kw)
    c = cp.Check(check, check)
    {"bom": ck.bom, "positions": ck.positions, "turns": ck.part_turns, "schematic": ck.board_nets}[check](c)
    return c


def test_a_column_that_may_hold_order_numbers_is_never_skipped_in_silence(gamepad, tmp_path):
    c = faults.Case(gamepad["dir"], gamepad["ref"].pcb_path.parent, tmp_path, cli())
    p, rows, cols = c.table("bom")
    for i, r in enumerate(rows):
        r.append("Mouser" if i == 0 else "81-GRM21")
    c.write(p, rows)
    got = one(c.dir, gamepad["ref"], "bom")
    assert got.status == "not checked" and "Mouser" in got.unchecked[0], got


def test_other_parts_with_one_footprint_may_be_turned_differently(gamepad, tmp_path):
    """D1 is a green LED and D2 a red one: each may have its own zero angle at the fab. A person says, nobody guesses."""
    c = faults.Case(gamepad["dir"], gamepad["ref"].pcb_path.parent, tmp_path, cli())
    faults._turn(c, "D1")
    got = one(c.dir, gamepad["ref"], "turns")
    assert got.status == "not checked" and not got.problems, got.problems
    assert any(p.startswith("D1 ") and "changed by 180" in p and "D2" in p for p in got.unchecked), got.unchecked
    assert one(c.dir, gamepad["ref"], "turns", turns={**gamepad["result"]["turns"], "D1": 180}).status == "passed"


@pytest.mark.parametrize("angle", [0, 45, 90])
def test_turns_on_the_bottom_are_not_read_by_guess(gamepad, tmp_path, angle):
    """One diode alone on the bottom. Turned round, it reads as right in one of the two ways fabs give such turns."""
    import pcbnew
    c = faults.Case(gamepad["dir"], gamepad["ref"].pcb_path.parent, tmp_path, cli())
    c.edit_board(lambda t: t + "\n")
    pcb = c.project / "gamepad.kicad_pcb"
    b = pcbnew.LoadBoard(str(pcb))
    d3 = next(f for f in b.GetFootprints() if f.GetReference() == "D3")
    d3.Flip(d3.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
    d3.SetOrientationDegrees(angle)
    pcbnew.SaveBoard(str(pcb), b)
    ref = cp.Reference(c.project, cli())
    try:
        rot = float(ref.positions["D3"]["Rot"])
        p, rows, cols = c.table("positions")
        row = next(r for r in rows if r[cols["ref"]] == "D3")
        row[cols["side"]] = "Bottom"

        def turns(given, **kw):
            row[cols["rot"]] = f"{given % 360:g}"
            c.write(p, rows)
            t = one(c.dir, ref, "turns", **kw)
            return [x for x in t.problems + t.unchecked if x.startswith("D3 ")]
        right = {"kicad": rot, "below": 180 - rot}
        said = turns(rot + 180)
        assert said, "a diode turned round passes without a word"
        if right["kicad"] % 180 != 90:
            assert "--bottom-turns" in said[0]
            for way, given in right.items():
                assert turns(given), "a right turn is only known as right once a person says how the fab gives it"
        for way, given in right.items():
            assert not turns(given, bottom=way)
            assert any("changed by 180" in x for x in turns(given + 180, bottom=way))
            assert any("accepted turns says 0" in x for x in turns(given + 180, bottom=way, turns={"D_SOD-123": 0}))
    finally:
        ref.close()


def test_a_one_pin_part_with_an_order_number_must_be_listed(tmp_path):
    c = faults.Case(NODEX / "fab" / "jlcpcb", NODEX, tmp_path, cli())

    def buy(t):
        i = t.index('(property "Reference" "TP1"')
        return t[:i] + '(property "LCSC" "C238130" (at 0 0 0) (layer "F.Fab") (hide yes))\n\t\t' + t[i:]
    ref = cp.Reference(NODEX, cli())
    try:
        got = one(c.dir, ref, "bom")
        assert not any("TP1" in p for p in got.problems) and any("TP1" in n for n in got.notes), got
    finally:
        ref.close()
    c.edit_board(buy)
    ref = cp.Reference(c.project, cli())
    try:
        assert any(p.startswith("TP1 (") and "not in the parts list" in p for p in one(c.dir, ref, "bom").problems)
        assert any(p.startswith("TP1 (") and "not in the position file" in p for p in one(c.dir, ref, "positions").problems)
    finally:
        ref.close()


def test_left_out_of_position_files_passes_only_when_the_schematic_agrees(gamepad, tmp_path):
    ref = faults._first_sheet_part(gamepad["facts"])
    c = faults.Case(gamepad["dir"], gamepad["ref"].pcb_path.parent, tmp_path, cli())
    p, rows, cols = c.table("positions")
    c.write(p, [r for r in rows if r[cols["ref"]] != ref])

    def edit(kind, old, new):
        def fn(t):
            for m in cp.re.finditer(rf"^\t\({kind}\b.*?^\t\)$", t, cp.re.M | cp.re.S):
                if f'(property "Reference" "{ref}"' in m[0]:
                    return t[:m.start()] + m[0].replace(old, new, 1) + t[m.end():]
        return fn
    c.edit_board(edit("footprint", "(attr smd", "(attr smd exclude_from_pos_files"))
    for agreed in (False, True):
        if agreed:
            c.edit_board(edit("symbol", "(on_board yes)", "(on_board yes)\n\t\t(in_pos_files no)"), ".kicad_sch")
        r = cp.Reference(c.project, cli())
        try:
            got = one(c.dir, r, "positions")
        finally:
            r.close()
        if agreed:
            assert got.status == "passed" and any(ref in n and "by hand" in n for n in got.notes), got
        else:
            assert any(p.startswith(f"{ref} (") and "leaves it out of position files" in p for p in got.problems), got


HEADER = "Ref,Val,Package,PosX,PosY,Rot,Side\n"


@pytest.mark.parametrize("files, wrong", [
    ({"front-pos.csv": "C1,1u,C,1,2,0,top\n", "back-pos.csv": "C2,1u,C,3,4,0,bottom\n"}, None),
    ({"front-pos.csv": "C1,1u,C,1,2,0,top\n", "back-pos.csv": ""}, None),                             # nothing on the bottom
    ({"front-pos.csv": "C1,1u,C,1,2,0,top\n", "old-pos.csv": "C1,1u,C,1,9,0,top\n"}, "for the top"),
    ({"all-pos.csv": "C1,1u,C,1,2,0,top\nC2,1u,C,3,4,0,bottom\n", "back-pos.csv": "C2,1u,C,3,9,0,bottom\n"}, "for the bottom"),
])
def test_position_files_of_different_sides_are_one_list(tmp_path, files, wrong):
    (tmp_path / "a.gtl").write_text("x")
    for n, body in files.items():
        (tmp_path / n).write_text(HEADER + body)
    got = cp.Package(tmp_path).problems
    assert [wrong in p for p in got] == [True] if wrong else not got, got
