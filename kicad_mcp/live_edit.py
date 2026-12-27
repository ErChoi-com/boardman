"""Copper and text on the board open in KiCad's PCB editor, over the same API as live.py: look at them, add, take away.
While KiCad has a board open the tools that edit files refuse it; these change it there, each call one step of its undo."""
from __future__ import annotations

from .answer import first
from .app import mcp
from .live import _find, _live_board

KINDS = ("tracks", "vias", "zones", "text", "nets")
MOST = 2000             # items of one call


def _layer(b, name: str) -> int:
    from kipy.util.board_layer import canonical_name, layer_from_canonical_name
    names = {b.get_layer_name(i).lower(): i for i in b.get_enabled_layers()} | {canonical_name(i).lower(): i for i in b.get_enabled_layers()}
    if str(name).lower() not in names:
        raise KeyError(f"no layer {name!r} on this board; there are {', '.join(sorted(canonical_name(i) for i in b.get_enabled_layers()))}")
    return layer_from_canonical_name(canonical_name(names[str(name).lower()]))


def _net(nets: dict, name: str):
    key = str(name)
    hit = nets.get(key) or nets.get("/" + key)
    if hit is None:
        near = [n for n in nets if key.lower().strip("/") in n.lower()][:10]
        raise KeyError(f"no net {name!r} on this board" + (f"; near it: {', '.join(near)}" if near else ""))
    return hit


def _mm(v) -> float:
    return round(v / 1e6, 4)


def _nm(v, what: str, low: float = -1e4) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not low < v < 1e4:
        raise ValueError(f"{what} must be a number of mm" + (" above 0" if low == 0 else ""))
    return round(v * 1e6)


def _row(kind: str, i) -> dict:
    from kipy.util.board_layer import canonical_name
    out: dict = {"id": i.id.value}
    if kind == "text":
        return {**out, "text": i.value, "layer": canonical_name(i.layer), "x_mm": _mm(i.position.x), "y_mm": _mm(i.position.y)}
    if getattr(i, "net", None) is not None:
        out["net"] = i.net.name
    if kind == "tracks":
        return {**out, "layer": canonical_name(i.layer), "width_mm": _mm(i.width), "from": [_mm(i.start.x), _mm(i.start.y)], "to": [_mm(i.end.x), _mm(i.end.y)]}
    if kind == "vias":
        return {**out, "x_mm": _mm(i.position.x), "y_mm": _mm(i.position.y), "size_mm": _mm(i.diameter), "drill_mm": _mm(i.drill_diameter)}
    box = i.bounding_box()
    return {**out, **({"name": i.name} if i.name else {}), "layers": [canonical_name(x) for x in i.layers], "rule_area": i.is_rule_area(), "filled": i.filled,
            "box_mm": [_mm(box.pos.x), _mm(box.pos.y), _mm(box.pos.x + box.size.x), _mm(box.pos.y + box.size.y)]}


@mcp.tool()
def live_items(kind: str, net: str | None = None, layer: str | None = None, region_mm: list[float] | None = None) -> dict:
    """What is on the open board now, saved or not: kind 'tracks', 'vias', 'zones' or 'text', each with the id that remove
    takes, or 'nets' (with how much copper each has). net, layer and region_mm [x1, y1, x2, y2] narrow it."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    _, b = _live_board()
    if kind == "nets":
        count = {n.name: [0, 0] for n in b.get_nets()}
        for at, items in enumerate((b.get_tracks(), b.get_vias())):
            for i in items:
                if i.net.name in count:
                    count[i.net.name][at] += 1
        rows = [{"net": n, "tracks": t, "vias": v} for n, (t, v) in sorted(count.items()) if n and (net is None or net.lower() in n.lower())]
        return {"count": len(rows), "nets": first(rows, 60)}
    got = {"tracks": b.get_tracks, "vias": b.get_vias, "zones": b.get_zones, "text": b.get_text}[kind]()
    rows = [_row(kind, i) for i in got if kind != "text" or hasattr(i, "position")]
    if net is not None:
        full = _net({n.name: n for n in b.get_nets()}, net).name
        rows = [r for r in rows if r.get("net") == full]
    if layer is not None:
        from kipy.util.board_layer import canonical_name
        name = canonical_name(_layer(b, layer))
        rows = [r for r in rows if name in r.get("layers", [r.get("layer", name)])]
    if region_mm is not None:
        x1, y1, x2, y2 = region_mm
        inside = lambda x, y: min(x1, x2) <= x <= max(x1, x2) and min(y1, y2) <= y <= max(y1, y2)      # noqa: E731
        rows = [r for r in rows if any(inside(*p) for p in (r.get("from"), r.get("to"), (r["x_mm"], r["y_mm"]) if "x_mm" in r else None,
                                                           r["box_mm"][:2] if "box_mm" in r else None) if p)]
    return {"count": len(rows), kind: first(rows, 60)}


@mcp.tool()
def live_add(tracks: list[dict] | None = None, vias: list[dict] | None = None, zones: list[dict] | None = None, text: list[dict] | None = None) -> dict:
    """Draw on the open board, as one undo step, all of it or nothing. tracks: [{'net': 'SDA', 'layer': 'F.Cu', 'width_mm': 0.2,
    'points': [[x, y], [x, y], ...]}]; vias: [{'net': 'GND', 'x_mm': , 'y_mm': , 'size_mm': 0.6, 'drill_mm': 0.3}]; zones:
    [{'net': 'GND', 'layers': ['B.Cu'], 'outline': [[x, y], ...], 'clearance_mm': 0.2}] (filled at once); text: [{'text': 'v1',
    'layer': 'F.SilkS', 'x_mm': , 'y_mm': , 'height_mm': 1}]. No rule check: run live(save={}) and run_drc after."""
    from kipy.board_types import BoardText, Track, Via, Zone
    from kipy.geometry import PolygonWithHoles, PolyLine, PolyLineNode, Vector2
    _, b = _live_board()
    nets = {n.name: n for n in b.get_nets()}
    at = lambda p: Vector2.from_xy(_nm(p[0], "x"), _nm(p[1], "y"))      # noqa: E731
    items: list = []
    try:
        for t in tracks or []:
            points = [at(p) for p in t["points"]]
            if len(points) < 2:
                raise ValueError("a track needs at least two points")
            for p, q in zip(points, points[1:]):
                s = Track()
                s.net, s.layer, s.width = _net(nets, t["net"]), _layer(b, t["layer"]), _nm(t["width_mm"], "width_mm", 0)
                s.start, s.end = p, q
                items.append(s)
        for v in vias or []:
            i = Via()
            i.position, i.net = at((v["x_mm"], v["y_mm"])), _net(nets, v["net"])
            size, drill = _nm(v["size_mm"], "size_mm", 0), _nm(v["drill_mm"], "drill_mm", 0)
            if drill >= size:
                raise ValueError("a via's drill_mm must be below its size_mm")
            i.diameter, i.drill_diameter = size, drill
            items.append(i)
        for z in zones or []:
            if len(z["outline"]) < 3:
                raise ValueError("a zone's outline needs at least three points")
            line = PolyLine()
            for p in z["outline"]:
                line.append(PolyLineNode.from_point(at(p)))
            line.closed = True
            shape = PolygonWithHoles()
            shape.outline = line
            i = Zone()
            i.layers, i.outline, i.net = [_layer(b, x) for x in z["layers"]], shape, _net(nets, z["net"])
            i.clearance, i.min_thickness = _nm(z.get("clearance_mm", 0.2), "clearance_mm"), _nm(z.get("min_width_mm", 0.25), "min_width_mm", 0)
            items.append(i)
        for t in text or []:
            i = BoardText()
            i.value, i.layer, i.position = str(t["text"]), _layer(b, t["layer"]), at((t["x_mm"], t["y_mm"]))
            size = _nm(t.get("height_mm", 1.0), "height_mm", 0)
            a = i.attributes
            a.size, a.stroke_width = Vector2.from_xy(size, size), round(size * 0.15)
            i.attributes = a
            items.append(i)
    except KeyError as e:
        raise KeyError(f"missing {e}" if str(e).strip("'").isidentifier() else e.args[0]) from None
    if not items:
        raise ValueError("give tracks, vias, zones or text")
    if len(items) > MOST:
        raise ValueError(f"{len(items)} items; at most {MOST} in one call")
    commit = b.begin_commit()
    try:
        made = b.create_items(items)
        if len(made) != len(items):
            raise RuntimeError(f"KiCad took {len(made)} of {len(items)} items, so none was kept")
        b.push_commit(commit, f"MCP: add {len(items)} item{'s' if len(items) > 1 else ''}")
    except BaseException:
        b.drop_commit(commit)
        raise
    if zones:
        b.refill_zones()
    return {"added": len(made), "ids": first([i.id.value for i in made], 40)}


@mcp.tool()
def live_remove(ids: list[str] | None = None, refs: list[str] | None = None, net: str | None = None) -> dict:
    """Take items off the open board, as one undo step: ids from items, footprints by reference, or net: every track and via of
    that net (to route it again). Nothing is removed when one of them isn't there."""
    _, b = _live_board()
    if not (ids or refs or net):
        raise ValueError("give ids, refs or net")
    gone: list = []
    if ids:
        have = {i.id.value: i for get in (b.get_tracks, b.get_vias, b.get_zones, b.get_text, b.get_shapes, b.get_footprints) for i in get() if hasattr(i, "id")}
        if missing := [i for i in ids if i not in have]:
            raise KeyError(f"not on the open board: {', '.join(missing)}")
        gone += [have[i] for i in dict.fromkeys(ids)]
    gone += [_find(b, r) for r in refs or []]
    if net:
        full = _net({n.name: n for n in b.get_nets()}, net).name
        gone += [i for get in (b.get_tracks, b.get_vias) for i in get() if i.net.name == full]
    if locked := [i.id.value for i in gone if getattr(i, "locked", False)]:
        raise ValueError(f"locked, so left alone: {', '.join(locked[:10])}")
    if gone:
        commit = b.begin_commit()
        try:
            b.remove_items(gone)
            b.push_commit(commit, f"MCP: remove {len(gone)} item{'s' if len(gone) > 1 else ''}")
        except BaseException:
            b.drop_commit(commit)
            raise
    return {"removed": len(gone)}


@mcp.tool()
def live_show(layers: list[str] | None = None, active: str | None = None) -> dict:
    """Choose what the editor shows the person: the visible layers and the active one. With nothing given, says what they are."""
    from kipy.util.board_layer import canonical_name
    _, b = _live_board()
    if layers is not None:
        b.set_visible_layers([_layer(b, x) for x in layers])
    if active is not None:
        b.set_active_layer(_layer(b, active))
    here = set(b.get_enabled_layers())          # KiCad also counts layers that this board hasn't got as visible
    return {"visible": [canonical_name(i) for i in b.get_visible_layers() if i in here], "active": canonical_name(b.get_active_layer())}
