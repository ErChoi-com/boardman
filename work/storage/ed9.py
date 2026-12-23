import sys; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/storage'); from sub import *
sub('kicad_mcp/hierarchy.py',('''        n = len(re.findall(r"\\(hierarchical_label ", child.read_text(encoding="utf-8")))
        lx, ly = 25.4, 25.4 + 5.08 * n
''','''        s = sc.Sch(str(child))
        lx, ly = next(p for p in ((25.4, round(25.4 + 5.08 * n, 4)) for n in itertools.count())
                      if sc._label_spot(s, *p) == (*p, []))     # the next place with nothing on it
'''))
before('tests/test_label_pairs_on_write.py','def test_only_the_final_state_counts(','''def test_a_sheet_pin_and_its_label_are_one_step(project, work, monkeypatch):
    """Fails if a sheet pin's label goes onto something in the sub-sheet, or if the parent keeps the pin when
    the label is refused."""
    sch = project["schematic"]
    HY.add_sheet(sch, "Sub", file="sub.kicad_sch")
    sub = work / "sub.kicad_sch"
    _put(sub, ("LOW", 25.4, 30.48), kind="hierarchical")        # one label, not at the first place
    _put(sub, ("NET", 25.4, 40.64))
    SC.add_wire(str(sub), [[25.4, 35.56], [50.8, 35.56]])
    at = [HY.add_sheet_pin(sch, "Sub", n)["child_label_at"] for n in ("P1", "P2", "P3")]
    assert at == [[25.4, 25.4], [25.4, 45.72], [25.4, 50.8]], at
    where = {t[1]: [float(v) for v in SC.S.first(t, "at")[1:3]]
             for _, _, _, t in PM._blocks(sub.read_text(encoding="utf-8"), ("hierarchical_label",))}
    assert [where[n] for n in ("P1", "P2", "P3")] == at and _pairs(sub) == []

    def onto_net(s, *a, **kw):
        return 25.4, 40.64, []
    monkeypatch.setattr(SC, "_label_spot", onto_net)
    monkeypatch.setattr(HY.itertools, "count", lambda: [3])
    _refused(lambda: HY.add_sheet_pin(sch, "Sub", "P4"), work, "NET", "P4")


''')
