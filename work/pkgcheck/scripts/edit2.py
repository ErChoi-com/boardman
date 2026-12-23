p='tests/outside/faults.py'; s=open(p).read()
def r(a,b,n=1):
    global s
    assert s.count(a)==n,(s.count(a),a); s=s.replace(a,b)
i=s.index('@fault("one of two alike diodes'); j=s.index('@fault("one track cut")')
s=s[:i]+'''@fault("one of two alike parts turned round (no list)")
def turned_twin(c, f):
    alike = defaultdict(list)
    for fp in f.board.footprints:
        p = f.parts.get(fp.ref)
        if p and fp.ref in f.ref.positions:
            alike[fp.name, fp.side, p.value, p.fields.get("LCSC", "")].append(fp.ref)
    # a diode or a chip if there are two alike, else any part
    twins = sorted((v for v in alike.values() if len(v) > 1), key=lambda v: (v[0][0] not in "DUQ", v))
    if not twins:
        raise NoRoom("no two parts alike")
    ref = twins[0][0]
    _turn(c, ref)
    c.no_list = True
    return [("turns", rf"\\b{ref}\\b.*the same part.*one of them is turned round")]


'''+s[j:]
r('''@fault("a part on the wrong side")''','''@fault("a wrong order number in the second column of numbers")
def wrong_second_number(c, f):
    p, rows, cols = c.table("bom")
    row = next((r for r in rows[1:] if "part" in cols and r[cols["part"]]), None)
    if not row:
        raise NoRoom("no order numbers")
    i, ref = cols["part"], re.split(r"[,\\s-]", row[cols["ref"]])[0]
    row[i] += "9"
    for r in rows:   # a right column of makers' numbers before it
        part = f.parts.get(re.split(r"[,\\s-]", r[cols["ref"]])[0])
        r.insert(i, "MPN" if r is rows[0] else part.fields.get("MPN", "") if part else "")
    c.write(p, rows)
    return [("bom", rf"\\b{ref}: order number")]


def _first_sheet_part(f):
    text = f.ref.sch.read_text(encoding="utf-8")
    for ref in sorted(f.ref.positions):
        if re.fullmatch(r"R\\d+", ref) and f'(property "Reference" "{ref}"' in text and f.parts[ref].footprint:
            return ref
    raise NoRoom("no resistor on the first sheet")


@fault("the schematic and the parts list want another footprint than the board has")
def other_footprint(c, f):
    ref = _first_sheet_part(f)
    old, new = f.parts[ref].footprint, "Resistor_SMD:R_2512_6332Metric"

    def change(t):
        for m in re.finditer(r"^\\t\\(symbol\\n.*?^\\t\\)$", t, re.M | re.S):
            if f'(property "Reference" "{ref}"' in m[0]:
                return t[:m.start()] + m[0].replace(old, new) + t[m.end():]
        return t
    c.edit_board(change, f.ref.sch.name)
    p, rows, cols = c.table("bom")
    row = next(r for r in rows if ref in re.split(r"[,\\s]+", r[cols["ref"]]))
    rest = [x for x in re.split(r"[,\\s]+", row[cols["ref"]]) if x != ref]
    mine = list(row)
    mine[cols["ref"]], mine[cols["footprint"]] = ref, new.split(":")[1]
    if rest:
        row[cols["ref"]] = ",".join(rest)
        rows.append(mine)
    else:
        rows[rows.index(row)] = mine
    for r in (row, mine):
        if "qty" in cols:
            r[cols["qty"]] = str(len(r[cols["ref"]].split(",")))
    c.write(p, rows)
    return [("bom", rf"\\b{ref}: footprint .*R_2512.*the board has"),
            ("schematic", rf"\\b{ref}: the schematic wants footprint .*R_2512.*the board has")]


@fault("do-not-populate on the board only: in the parts list, without a position")
def dnp_on_the_board_only(c, f):
    ref = _first_sheet_part(f)

    def mark(t):
        for m in re.finditer(r"^\\t\\(footprint .*?^\\t\\)$", t, re.M | re.S):
            if f'(property "Reference" "{ref}"' in m[0]:
                return t[:m.start()] + re.sub(r"\\(attr ([^)]*)\\)", r"(attr \\1 dnp)", m[0], count=1) + t[m.end():]
        return t
    c.edit_board(mark)
    p, rows, cols = c.table("positions")
    c.write(p, [r for r in rows if r[cols["ref"]] != ref])
    return [("positions", rf"\\b{ref} \\(.*is not in the position file: .*the board marks it do-not-populate"),
            ("schematic", rf"\\b{ref}: the schematic fits it, the board marks it do-not-populate")]


@fault("a part on the wrong side")''')
r('def plant(name, package, facts, tmp, cli, turns=None):','def plant(name, package, facts, tmp, cli, turns=None, bottom=None):')
r('''cli=cli, turns=None if c.no_list else turns)''','''cli=cli, turns=None if c.no_list else turns,
                 bottom_turns=bottom)''')
r('''    ap.add_argument("--kicad-cli", dest="cli")
''','''    ap.add_argument("--bottom-turns", choices=("kicad", "below"), help="as for check_package.py")
    ap.add_argument("--kicad-cli", dest="cli")
''')
r('good = cp.check(a.package, ref)','good = cp.check(a.package, ref, bottom_turns=a.bottom_turns)')
r('Path(tmp), cli, good["turns"])','Path(tmp), cli, good["turns"], a.bottom_turns)')
open(p,'w').write(s)

p='tests/outside/test_check_package.py'; s=open(p).read()
i=s.index('def test_a_4_layer_kicad_demo'); j=s.index('def test_nodex_package')
s=s[:i]+'''def demo(name):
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


'''+s[j:]
s=s.rstrip('\n')+'''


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
    c.edit_board(lambda t: t + "\\n")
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
        return t[:i] + '(property "LCSC" "C238130" (at 0 0 0) (layer "F.Fab") (hide yes))\\n\\t\\t' + t[i:]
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
            for m in cp.re.finditer(rf"^\\t\\({kind}\\b.*?^\\t\\)$", t, cp.re.M | cp.re.S):
                if f'(property "Reference" "{ref}"' in m[0]:
                    return t[:m.start()] + m[0].replace(old, new, 1) + t[m.end():]
        return fn
    c.edit_board(edit("footprint", "(attr smd", "(attr smd exclude_from_pos_files"))
    for agreed in (False, True):
        if agreed:
            c.edit_board(edit("symbol", "(in_pos_files yes)", "(in_pos_files no)"), ".kicad_sch")
        r = cp.Reference(c.project, cli())
        try:
            got = one(c.dir, r, "positions")
        finally:
            r.close()
        if agreed:
            assert got.status == "passed" and any(ref in n and "by hand" in n for n in got.notes), got
        else:
            assert any(p.startswith(f"{ref} (") and "leaves it out of position files" in p for p in got.problems), got


HEADER = "Ref,Val,Package,PosX,PosY,Rot,Side\\n"


@pytest.mark.parametrize("files, wrong", [
    ({"front-pos.csv": "C1,1u,C,1,2,0,top\\n", "back-pos.csv": "C2,1u,C,3,4,0,bottom\\n"}, None),
    ({"front-pos.csv": "C1,1u,C,1,2,0,top\\n", "back-pos.csv": ""}, None),                             # nothing on the bottom
    ({"front-pos.csv": "C1,1u,C,1,2,0,top\\n", "old-pos.csv": "C1,1u,C,1,9,0,top\\n"}, "for the top"),
    ({"all-pos.csv": "C1,1u,C,1,2,0,top\\nC2,1u,C,3,4,0,bottom\\n", "back-pos.csv": "C2,1u,C,3,9,0,bottom\\n"}, "for the bottom"),
])
def test_position_files_of_different_sides_are_one_list(tmp_path, files, wrong):
    (tmp_path / "a.gtl").write_text("x")
    for n, body in files.items():
        (tmp_path / n).write_text(HEADER + body)
    got = cp.Package(tmp_path).problems
    assert [wrong in p for p in got] == [True] if wrong else not got, got
'''
s=s.replace("""fp.name.endswith""","""fp.name.endswith""")
open(p,'w').write(s)
p='README.md'; s=open(p).read()
def r(a,b,n=1):
    global s
    assert s.count(a)==n,(s.count(a),a); s=s.replace(a,b)
r('''| Board nets | The schematic |''','''| Board nets, footprints, values, order numbers and do-not-populate marks | The schematic |''')
r('''| Parts list and positions: each fitted part once, value, order number, side, x, y | Schematic and KiCad's position export |''','''| Parts list and positions: each fitted part once, value, footprint, every column of order numbers, side, x, y | Schematic, board and KiCad's position export |''')
r('''It fails a part turned unlike others with
the same footprint.''','''It fails a part turned unlike
another copy of the same part; other parts that only share the footprint may differ.''')
r('''lone diode turned round can't be told from a wanted turn without the list.
''','''lone diode turned round can't be told from a wanted turn without the list.

Turns of parts on the bottom are given in two ways: as KiCad does, or as seen from below (180 - KiCad's, which `fab_package`
writes). A file does not say which, so without `--bottom-turns kicad` or `--bottom-turns below` they are not checked.
''')
r('breaks copies of the package in 30-odd ways','breaks copies of the package in more than 30 ways')
open(p,'w').write(s)
