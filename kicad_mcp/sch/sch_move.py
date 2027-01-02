"""Moving a symbol with what hangs on its pins, and no net changed by it."""
from __future__ import annotations

from ..app import mcp
from ..calc.plane import on_segment
from ..kicad import sexpr as S
from .nets_kept import joins, unlike
from .schematic import GRID, Sch, _pin_positions, _pk, _prop, _shift_block, _snap, _sym_summary, _wire


@mcp.tool()
def move_schematic_symbol(schematic_path: str, ref: str, x_mm: float, y_mm: float,
                          relative: bool = False, rotation_deg: float | None = None, drag_wires: bool = True) -> dict:
    """Move a symbol (and its field labels) to (x_mm, y_mm), or by that offset when relative=True;
    rotation_deg turns it too. With drag_wires (default) the connections follow like a drag in
    Eeschema: a short stub that ends at a label, no-connect or power symbol moves rigidly with it
    (taking those along), any other wire is re-drawn to the new pin with a bend or two, a pin that touched
    another part's pin gets a wire to it, and labels, junctions, no-connect flags and power symbols
    sitting on its pins move too. Where no such drawing keeps every net as it was (the symbol or a wire
    would land on something else), nothing is written and the answer names the pins. A pin that had no
    connection and now touches one is in now_connected. drag_wires=False moves the symbol alone."""
    sch = Sch(schematic_path)
    s, e, t = sch.find_symbol(ref)
    info = _sym_summary(t)
    dx = _snap(x_mm if relative else x_mm - info["x_mm"])
    dy = _snap(y_mm if relative else y_mm - info["y_mm"])
    was = sch.text
    block = _shift_block(was[s:e], dx, dy, rotation_deg)
    counts, now = {}, {}
    if drag_wires and (dx or dy or rotation_deg is not None):
        before, trouble = joins(sch), ""
        for way in range(4):
            sch.text = was[:s] + block + was[e:]
            counts = _drag(sch, t, ref, rotation_deg is None or float(rotation_deg) == info["rotation_deg"], way)
            said, now = unlike(before, joins(sch))
            if not said:
                break
            trouble = trouble or said
        else:
            raise ValueError(f"moving {ref} there would {trouble}; nothing was written. Choose another place, or "
                             "drag_wires=False to move the symbol alone and wire it after")
    else:
        sch.text = was[:s] + block + was[e:]
    sch.save()
    out = _sym_summary(sch.find_symbol(ref)[2])
    if drag_wires:
        out.update(wires_moved=counts.get("moved", 0), wires_rerouted=counts.get("rerouted", 0))
    now = {q: on for q, on in now.items() if q.startswith(f"{ref}.")} or now
    from .sch_project_more import _not_read
    return out | ({"now_connected": now} if now else {}) | _not_read(sch)


def _bent(o, newp, flat: bool, way: int) -> list:
    """The points of a wire from o to newp. way 0: one bend, flat at the pin or upright there; 1: the other one; 2 and 3: two bends,
    halfway across or halfway up (beside the line, when it is straight)."""
    if way > 1:
        i = way - 2
        half = _snap((o[i] + newp[i]) / 2) if abs(o[i] - newp[i]) > 2 * GRID - 1e-6 else o[i] + 2 * GRID
        pts = [list(o), list(o), list(newp), list(newp)]
        pts[1][i] = pts[2][i] = round(half, 4)
        return [p for p, before in zip(pts, [None, *pts]) if p != before]
    if abs(o[0] - newp[0]) < 1e-6 or abs(o[1] - newp[1]) < 1e-6:
        return [list(o), list(newp)]
    return [list(o), [o[0], newp[1]] if flat != (way == 1) else [newp[0], o[1]], list(newp)]


def _drag(sch, before, ref: str, rigid_ok: bool, way: int) -> dict:
    """What hung on a symbol's pins follows it, in sch.text, where the symbol already stands at its new place. before: the
    symbol's tree at the old one. way: how each wire that is drawn anew bends (_bent)."""
    old_pins = {p["pin"]: (p["x_mm"], p["y_mm"]) for p in _pin_positions(sch, before)}
    me, _, t2 = sch.find_symbol(ref)
    new_pins = {p["pin"]: (p["x_mm"], p["y_mm"]) for p in _pin_positions(sch, t2)}
    delta = {_pk(*old_pins[k]): (new_pins[k][0] - old_pins[k][0], new_pins[k][1] - old_pins[k][1], new_pins[k])
             for k in old_pins if k in new_pins}
    text = sch.text
    items = []  # (start, end, head, tree)
    for head in ("wire", "label", "global_label", "hierarchical_label", "no_connect", "junction", "symbol", "sheet"):
        for bs, be in S.top_level_blocks(text, head):
            items.append((bs, be, head, S.parse(text[bs:be])))
    wires = [(bs, be, [(float(xy[1]), float(xy[2])) for xy in S.find(S.first(tr, "pts"), "xy")])
             for bs, be, h, tr in items if h == "wire"]
    wires = [w for w in wires if len(w[2]) == 2]
    at_pt: dict = {}         # what sits at each point, apart from wires
    sym_pins: dict = {}      # (start, end, is a power symbol) of the symbols with a pin there; a sheet's pin counts as a part's
    for bs, be, h, tr in items:
        if h in ("label", "global_label", "hierarchical_label", "no_connect", "junction"):
            a = S.first(tr, "at")
            at_pt.setdefault(_pk(a[1], a[2]), []).append((bs, be, h))
        elif h == "sheet":
            for pin in S.find(tr, "pin"):
                a = S.first(pin, "at")
                sym_pins.setdefault(_pk(a[1], a[2]), []).append((bs, be, False))
        elif h == "symbol" and bs != me and S.first(tr, "lib_id"):
            try:
                pins = _pin_positions(sch, tr)
            except KeyError:
                continue
            power = len(pins) == 1 and (_prop(tr, "Reference") or "").startswith("#")
            for p in pins:
                sym_pins.setdefault(_pk(p["x_mm"], p["y_mm"]), []).append((bs, be, power))
    ends: dict = {}
    for _, _, (a, b) in wires:
        ends[_pk(*a)] = ends.get(_pk(*a), 0) + 1
        ends[_pk(*b)] = ends.get(_pk(*b), 0) + 1
    edits = {}  # (start, end) -> new text
    drawn: list[str] = []
    moved_wires = rerouted = 0

    def shift_item(bs, be, ddx, ddy):
        edits[(bs, be)] = _shift_block(text[bs:be], ddx, ddy)

    def lines(pts):
        return [_wire([a, b]) for a, b in zip(pts, pts[1:])]

    for bs, be, (a, b) in wires:
        flat = abs(a[1] - b[1]) < 1e-6      # was horizontal: keep the pin end horizontal
        ka, kb = _pk(*a), _pk(*b)
        if ka in delta and kb in delta:      # from one of its pins to another: both ends go
            if ka != kb:
                edits[(bs, be)] = "\n\t".join(lines(_bent(delta[ka][2], delta[kb][2], flat, way)))
                moved_wires += 1
            continue
        for pin_end, other in ((a, b), (b, a)):
            k = _pk(*pin_end)
            if k not in delta:
                continue
            ddx, ddy, newp = delta[k]
            # a wire that others join along its middle (a dot, a label) stays as far as the joint nearest to the pin
            mid = [q for q, on in at_pt.items() if q not in (ka, kb) and any(h != "no_connect" for *_, h in on) and on_segment(q, a, b, 1e-4)]
            if mid:
                j = min(mid, key=lambda q: abs(q[0] - k[0]) + abs(q[1] - k[1]))  # noqa: B023
                edits[(bs, be)] = "\n\t".join(lines([list(other), list(j)]) + lines(_bent(j, newp, flat, way)))
                rerouted += 1
                continue
            ko = _pk(*other)
            others = sym_pins.get(ko, [])
            free = (ends.get(ko, 0) == 1 and all(pw for _, _, pw in others)
                    and not any(h == "junction" for _, _, h in at_pt.get(ko, [])))
            if rigid_ok and free:
                edits[(bs, be)] = _wire([[a[0] + ddx, a[1] + ddy], [b[0] + ddx, b[1] + ddy]])
                for ls, le, _ in at_pt.get(ko, []):
                    shift_item(ls, le, ddx, ddy)
                for ps, pe, _ in others:
                    shift_item(ps, pe, ddx, ddy)
                moved_wires += 1
            else:
                edits[(bs, be)] = "\n\t".join(lines(_bent(other, newp, flat, way)))
                rerouted += 1
    for k, (ddx, ddy, newp) in delta.items():
        for ls, le, _ in at_pt.get(k, []):       # labels / flags / junctions sitting right on a pin
            if (ls, le) not in edits:
                shift_item(ls, le, ddx, ddy)
        touching = sym_pins.get(k, [])
        for ps, pe, power in touching:           # so does a power symbol; another part's pin stays, and gets a wire
            if power and (ps, pe) not in edits:
                shift_item(ps, pe, ddx, ddy)
        if any(not power for *_, power in touching) and (ddx or ddy):
            drawn += lines(_bent(k, newp, False, way))
            rerouted += 1
    for (bs, be), new in sorted(edits.items(), reverse=True):
        text = text[:bs] + new + text[be:]
    sch.text = text
    for wire in drawn:
        sch.insert(wire)
    return {"moved": moved_wires, "rerouted": rerouted}
