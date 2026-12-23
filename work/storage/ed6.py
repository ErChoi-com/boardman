import sys; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/storage'); from sub import *
f='kicad_mcp/schematic.py'
before(f,'''@mcp.tool()
def add_label(schematic_path''','''def _touching(sch: "Sch", x: float, y: float, near: float = 0) -> list[tuple[str, tuple]]:
    """What a label at (x, y) is attached to: pins, sheet pins, wire and bus ends, the wire it lies on and
    labels at the same place, as (what, where). near: only pins and ends, up to this far away, closest first."""
    tree, ends, lines = sch.tree, [], []
    for _, _, t in sch.placed():
        try:
            ends += [(f"pin {p['pin']}", (p["x_mm"], p["y_mm"])) for p in _pin_positions(sch, t)]
        except KeyError:        # its library symbol is missing: no pins to go by
            continue
    for sh in S.find(tree, "sheet"):
        name = next((p[2] for p in S.find(sh, "property") if p[1] in ("Sheetname", "Sheet name")), "")
        ends += [(f"sheet pin {name}.{p[1]}", tuple(map(float, S.first(p, "at")[1:3]))) for p in S.find(sh, "pin")]
    for head in ("wire", "bus"):
        for w in S.find(tree, head):
            pts = [(float(p[1]), float(p[2])) for p in S.find(S.first(w, "pts"), "xy")]
            ends += [(f"the end of a {head}", p) for p in (pts[0], pts[-1])]
            lines += [(f"a {head}", a, b) for a, b in zip(pts, pts[1:])]
    for be in S.find(tree, "bus_entry"):
        (ax, ay), (dx, dy) = (map(float, S.first(be, k)[1:3]) for k in ("at", "size"))
        ends += [("a bus entry", p) for p in ((ax, ay), (ax + dx, ay + dy))]
    if near:
        off = sorted((math.hypot(p[0] - x, p[1] - y), i) for i, (_, p) in enumerate(ends))
        return [ends[i] for d, i in off if d <= near]
    labels = [(f"{head.replace('_', ' ')} {str(lb[1])!r}", tuple(map(float, S.first(lb, "at")[1:3])))
              for head in ("label", "global_label", "hierarchical_label") for lb in S.find(tree, head)]
    at = [(what, p) for what, p in ends + labels if math.hypot(p[0] - x, p[1] - y) < 1e-4]
    for what, (ax, ay), (bx, by) in lines:
        d = math.hypot(bx - ax, by - ay)
        if d and abs((bx - ax) * (y - ay) - (by - ay) * (x - ax)) / d < 1e-4 \\
                and 1e-4 < ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / d < d - 1e-4:
            at.append((what, (x, y)))
    return at


def _label_spot(sch: "Sch", x: float, y: float) -> tuple[float, float, list[str]]:
    """Where a label asked for at (x, y) goes: right there if that is on something, else on the closest pin
    or wire end within half a grid step, else on the grid; and what it is attached to there."""
    if not _touching(sch, x, y):
        near = _touching(sch, x, y, near=GRID / 2)
        x, y = near[0][1] if near else (_snap(x), _snap(y))
    return round(x, 4), round(y, 4), list(dict.fromkeys(what for what, _ in _touching(sch, x, y)))


''')
sub(f,('''    A label touching a wire end or pin names that net."""
''','''    A label touching a wire end or pin names that net. It is put on the pin or wire end within half a grid
    step (0.635 mm) of the point, else on the 1.27 mm grid; the answer says where it went and what it touches."""
'''),('''    sch.insert(_label_block(kind, text, _snap(x_mm), _snap(y_mm), rotation_deg))
    sch.save()
    return f"Added {kind} label {text!r}"
''','''    x, y, on = _label_spot(sch, x_mm, y_mm)
    sch.insert(_label_block(kind, text, x, y, rotation_deg))
    sch.save()
    return f"Added {kind} label {text!r} at ({x:g}, {y:g}), " + (
        f"on {', '.join(on)}" if on else "connected to nothing: no pin, wire or label is there")
'''))
