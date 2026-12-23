import sys
from ed import edit,app
P='kicad_mcp/sch_project_more.py'; T='tests/test_sch_connectivity.py'; Q='kicad_mcp/schematic.py'
s=sys.argv[1]
if s=='C':
    edit(P,[('                if power and by_name:\n','                if power and by_name and pin["type"] == "power_in":   # a PWR_FLAG names no net\n')])
    app(T,'''

def test_two_rails_with_a_flag_each_are_two_nets(project):
    """Catches: PWR_FLAG taken for a net name, which joins every flagged rail and ground into one."""
    sch, pins = project["schematic"], []
    for y, rail in ((50.8, "power:+5V"), (101.6, "power:GND")):
        r = SC.add_symbol(sch, "Device:R", 50.8, y)
        pins += r["pins"]
        at = r["pins"][0]
        SC.add_symbol(sch, rail, at["x_mm"], at["y_mm"])
        SC.add_symbol(sch, "power:PWR_FLAG", at["x_mm"], at["y_mm"])
    _as_kicad(sch, pins)
''')
if s=='D':
    edit(P,[('self.union(node, ("NAME", "global" if head == "global_label" else "sheet", str(lb[1])))','self.union(node, ("NAME", str(lb[1])))'),
      ('self.union(node, ("NAME", "global", SC._prop(sym, "Value") or ""))','self.union(node, ("NAME", SC._prop(sym, "Value") or ""))'),
      ('''    power = sorted({str(nm[2]) for nm in list(c.p) if isinstance(nm, tuple) and nm[:2] == ("NAME", "global")
''','''    power = sorted({str(nm[1]) for nm in list(c.p) if isinstance(nm, tuple) and nm[0] == "NAME"
'''),
      ('''same text join (local / hierarchical on this sheet, global everywhere), power symbols by value."""
''','''same text join, whatever their kind, and so do power symbols by value."""
''')])
    app(T,'''

def test_names_join_whatever_kind_they_are(project):
    """A local label, a global label and a power symbol of one name are one net on a sheet."""
    sch, pins = project["schematic"], []
    for i, kind in enumerate(("local", "global", "hierarchical", "power")):
        r = SC.add_symbol(sch, "Device:R", 50.8 + 25.4 * i, 50.8)
        pins += r["pins"]
        if kind == "power":
            SC.add_symbol(sch, "power:+5V", r["pins"][0]["x_mm"], r["pins"][0]["y_mm"])
        else:
            SC.label_pin(sch, r["pins"][0]["pin"], "+5V", kind=kind)
    _as_kicad(sch, pins)
''')
if s=='E':
    edit(Q,[('''                         "length": float(S.first(p, "length")[1])''','''                         "hidden": any(c == "hide" or isinstance(c, list) and c[:2] == ["hide", "yes"] for c in p[3:]),
                         "length": float(S.first(p, "length")[1])''')])
    edit(P,[('''            power = _is_power(sch, sym)
            for pin in pins:
''','''            power = _is_power(sch, sym)
            hidden = {p["number"] for p in SC._lib_pins(sch.lib_symbol_tree(SC._lib_key(sym)), SC._sym_summary(sym)["unit"]) if p["hidden"]}
            for pin in pins:
'''),
    ('''                    self.union(node, ("NAME", SC._prop(sym, "Value") or ""))
''','''                    self.union(node, ("NAME", SC._prop(sym, "Value") or ""))
                elif not power and pin["type"] == "power_in" and pin["pin"].rpartition(".")[2] in hidden:
                    self.by_pin_name.add(node)
                    if by_name:
                        self.union(node, ("NAME", pin["name"]))
'''),
    ('''        self.at: dict = {}      # key -> [node]
''','''        self.at: dict = {}      # key -> [node]
        self.by_pin_name: set = set()   # hidden power inputs: on the net of their own name with no wire
'''),
    ('and so do power symbols by value."""','and so do power symbols by value\n    and a part\'s hidden power inputs by pin name."""'),
    ('if power or p["type"] == "no_connect":','if power or p["type"] == "no_connect" or node in c.by_pin_name:')])
    app(T,'''

def test_a_hidden_supply_pin_is_on_the_net_of_its_name(project):
    """Old logic symbols hide their supply pins, and KiCad joins those by name with no wire."""
    sch, pins = project["schematic"], []
    for i in range(2):
        pins += SC.add_symbol(sch, "Regulator_Linear:AMS1117-3.3", 50.8 + 50.8 * i, 50.8)["pins"]
    r = SC.add_symbol(sch, "Device:R", 50.8, 101.6)
    SC.add_symbol(sch, "power:GND", r["pins"][1]["x_mm"], r["pins"][1]["y_mm"])
    _edit(sch, lambda t: re.sub(r'(\\(pin power_in line)((?:(?!\\(pin )[\\s\\S])*?\\(name "GND")', r"\\1 (hide yes)\\2", t, count=1))
    _as_kicad(sch, pins + r["pins"])
''')
if s=='F':
    edit(P,[('''        for be in S.find(tree, "bus_entry"):
            at, size = S.first(be, "at"), S.first(be, "size")
            a = add("entry", float(at[1]), float(at[2]))
            b = add("entry", float(at[1]) + float(size[1]), float(at[2]) + float(size[2]))
            self.union(a, b)
''','''        buses = [seg for bus in S.find(tree, "bus") for pts in [_wire_pts(bus)] for seg in zip(pts, pts[1:])]
        for be in S.find(tree, "bus_entry"):
            at, size = S.first(be, "at"), S.first(be, "size")
            x0, y0 = float(at[1]), float(at[2])
            ends = [(x, y) for x, y in ((x0, y0), (x0 + float(size[1]), y0 + float(size[2])))
                    if not any(_on_segment(x, y, a, b, 1e-3) for a, b in buses)]
            nodes = [add("entry", x, y) for x, y in ends]
            if len(nodes) == 2:
                self.union(*nodes)
'''),("power inputs by pin name.\"\"\"","power inputs by pin name. A bus entry's end on a bus joins nothing.\"\"\"")])
    app(T,'''

def test_two_bus_entries_at_one_point_of_the_bus_are_two_nets(project):
    """Catches: the entries' ends on the bus taken for wire ends that meet, which joins the two members."""
    sch, pins = project["schematic"], []
    U.add_bus(sch, [[101.6, 50.8], [101.6, 101.6]])
    U.add_bus_label(sch, "D[0..1]", 101.6, 50.8)
    for i, dy in enumerate((2.54, -2.54)):
        e = U.add_bus_entry(sch, 101.6, 76.2, 2.54, dy)
        r = SC.add_symbol(sch, "Device:R", 127, 76.2 + dy * 10, rotation_deg=90)
        pins += r["pins"]
        end = min(r["pins"], key=lambda p: p["x_mm"])
        SC.add_wire(sch, [[104.14, 76.2 + dy], [104.14, end["y_mm"]], [end["x_mm"], end["y_mm"]]])
        SC.add_label(sch, f"D{i}", 104.14, end["y_mm"])
    _as_kicad(sch, pins)
''')
if s=='0':
    edit(T,[('''    return {".".join(re.match(r"Symbol (\\S+) (?:\\[\\S+\\] )?(?:Hidden pin|Pin) (\\S+)", v["items"][0]["description"]).groups())
            for s in rep["sheets"] for v in s["violations"] if v["type"] == "pin_not_connected"}
''','''    return {f"{m[1]}.{m[2]}" for s in rep["sheets"] for v in s["violations"] if v["type"] == "pin_not_connected"
            if (m := re.match(r"Symbol (\\S+) (?:Hidden pin|Pin) (\\S+)", v["items"][0]["description"]))}
''')])
if s=='G':
    edit(P,[('    def __init__(self, sch: SC.Sch, by_name: bool = True):\n','    def __init__(self, sch: SC.Sch, by_name: bool = True, refs: dict | None = None):\n'),
    ('''            power = _is_power(sch, sym)
            hidden =''','''            if ref := (refs or {}).get(str((S.first(sym, "uuid") or [None, None])[1])):
                pins = [p | {"pin": f"{ref}.{p['pin'].rpartition('.')[2]}"} for p in pins]
            power = _is_power(sch, sym)
            hidden ='''),
    ('''@mcp.tool()
def schematic_connections_at(''','''def _kicad_refs(sch: SC.Sch) -> dict:
    """{symbol uuid: the reference KiCad gives it} for a sheet used once. KiCad reads it from the symbol's instances; the
    Reference field may hold another project's, as after a sheet is copied."""
    refs = {str(S.first(t, "uuid")[1]): {str(q[1]): str(S.first(q, "reference")[1]) for p in S.find(S.first(t, "instances"), "project")
                                         for q in S.find(p, "path")} for _, _, t in sch.placed()
            if S.first(t, "instances") and S.first(t, "uuid")}
    if all(len(set(r.values())) < 2 for r in refs.values()):
        return {}
    _, paths = H.instance_paths(sch.path)
    return {u: r[paths[0]] for u, r in refs.items() if len(paths) == 1 and paths[0] in r}


@mcp.tool()
def schematic_connections_at('''),
    ('    c = _Conn(sch, by_name=True)\n','    c = _Conn(sch, by_name=True, refs=_kicad_refs(sch))\n'),
    ('''    c = _Conn(sch, by_name=False)
    members = c.members()
    out = []
''','''    c = _Conn(sch, by_name=False, refs=_kicad_refs(sch))
    members = c.members()
    out = []
''')])
    app(T,'''

def test_parts_are_named_as_in_this_project_not_the_one_they_came_from(project):
    """A sheet copied from another project keeps that one's references in the fields; KiCad goes by the instances.
    Catches: two parts called R1, and the net of one told for the other."""
    sch = project["schematic"]
    pins = _wired(sch)
    s = SC.Sch(sch)
    a, b, _ = s.find_symbol("R2")
    block = s.text[a:b].replace('(property "Reference" "R2"', '(property "Reference" "R1"')
    block = block.replace("(instances", """(instances
			(project "elsewhere"
				(path "/00000000-0000-4000-8000-000000000001"
					(reference "R1")
					(unit 1)
				)
			)""")
    Path(sch).write_text(s.text[:a] + block + s.text[b:], encoding="utf-8")
    _as_kicad(sch, pins)
''')
