"""Net edits on one schematic sheet: give a wired net a name, move a pin onto another net.
Both are checked against kicad-cli's own netlist and leave the file as it was when the result is wrong."""
from __future__ import annotations

from . import schematic as SC
from . import sexpr as S
from .app import mcp
from .sch_drawing_check import label_claimer, refuse_label_on_label
from .sch_project_more import _Conn, _blocks, _cut_line, _is_power, _key, _on_segment, _sch, _text, _wire_pts


def _name_ok(name: str) -> str:
    from .sch_router import _NAME_OK
    _text(name, "net name", 200)
    if not _NAME_OK.fullmatch(name) or "/" in name:
        raise ValueError(f"Bad net name {name!r}: no spaces, slashes, quotes, braces, parentheses or backslashes")
    return name


def _pin_node(c: _Conn, pin: str):
    for p, node, power in c.pins:
        if p["pin"] == pin and not power:
            return p, node
    raise KeyError(f"No pin {pin!r} on this sheet")


def _label_spot(c: _Conn, root, fits=lambda at, ang: True):
    """A point of the net `root` where a label joins it and nothing else: a wire end or bend first
    (the text then clears the part), else the pin's own end. Of those, the first where
    fits(point, angle) holds, trying the wire's own direction first, then the others; if none
    fits, the first such point. Returns ((x, y), angle, fits) or None."""
    def safe(k):
        if any(c.find(nd) != root for nd in c.at.get(k, [])):
            return False
        return all(c.find(nd) == root for nd, a, b in c.wires if _on_segment(k[0], k[1], a, b, 1e-3))
    pin_pts = {_key(p["x_mm"], p["y_mm"]) for p, _, _ in c.pins}
    ends = []
    for nd, a, b in c.wires:
        if c.find(nd) == root:
            ang = 0 if abs(a[1] - b[1]) < 1e-6 else 90
            ends += [(_key(*a), ang), (_key(*b), ang)]
    spots = [e for e in sorted(ends, key=lambda e: (e[0] in pin_pts, e[0])) if safe(e[0])]
    spots += [(k, 0) for k in (_key(p["x_mm"], p["y_mm"]) for p, nd, _ in c.pins if c.find(nd) == root) if safe(k)]
    # then any grid point along the net's wires: a label joins a wire anywhere along it
    seen = {k for k, _ in spots}
    for nd, a, b in c.wires:
        if c.find(nd) != root:
            continue
        ang = 0 if abs(a[1] - b[1]) < 1e-6 else 90
        n = int(round((abs(a[0] - b[0]) + abs(a[1] - b[1])) / SC.GRID))
        for i in range(1, n):
            k = _key(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n)
            if k not in seen and safe(k):
                seen.add(k)
                spots.append((k, ang))
    for k, ang in spots:
        for a in (ang, ang + 180, (ang + 90) % 360, (ang + 270) % 360):
            if fits(k, a):
                return k, a, True
    return (*spots[0], False) if spots else None


@mcp.tool()
def name_net(schematic_path: str, pin: str, name: str) -> dict:
    """Name the net that `pin` is on (a net drawn only as wires is named after a pin by KiCad, like
    Net-(D1-A)): puts a local label on one of its wires, so the net becomes '/<name>'. Nothing else
    moves. A net that already has a label keeps it (rename_net changes that one), and a name another
    net on this sheet already uses is refused (that would join the two nets)."""
    return name_nets(schematic_path, {pin: name})[0]


def name_nets(schematic_path: str, names: dict, join: bool = False) -> list:
    """name_net for many nets at once ({pin: name}), reading the sheet once. join=True: pieces that are
    meant to be one net may share a name (reconnect_pin ties a split net back together this way)."""
    for p_, n_ in names.items():
        _text(p_, "pin", 100)
        _name_ok(n_)
    sch = _sch(schematic_path)
    c = _Conn(sch, by_name=False)
    taken = {t.casefold(): c.find(nd) for _, t, _, nd in c.labels}  # KiCad flags names that differ by case
    power, rails = set(), {}  # power-symbol values, and the rail each power symbol's net is
    for _, _, t in sch.placed():
        if _is_power(sch, t) and SC._prop(t, "Value") != "PWR_FLAG":  # a flag marks a rail, it names none
            v = SC._prop(t, "Value")
            power.add(v)
            for q in SC._pin_positions(sch, t):
                for nd in c.at.get(_key(q["x_mm"], q["y_mm"]), []):
                    rails[c.find(nd)] = v
    fits = label_claimer(sch)  # where a label's text clears every other text, body and wire
    out, added = [], {}  # net -> the name this call gave it
    for pin, name in names.items():
        pin = _pin_number(sch, pin)
        _, node = _pin_node(c, pin)
        root = c.find(node)
        has = sorted({t for _, t, _, nd in c.labels if c.find(nd) == root} | ({rails[root]} if root in rails else set())
                     | ({added[root]} if root in added else set()))
        if name in has:
            out.append({"pin": pin, "net": name, "added": False})
            continue
        if has:
            raise ValueError(f"The net of {pin} is already named {has[0]!r}"
                             + ("" if root in rails else "; rename_net changes that name"))
        if name.casefold() in {v.casefold() for v in power} or (
                name.casefold() in taken and taken[name.casefold()] != root and not join):
            raise ValueError(f"{name!r} already names another net on this sheet; naming this one so would join them")
        spot = _label_spot(c, root, lambda at, ang: fits("label", name, at, ang))
        if spot is None:
            raise ValueError(f"No free point on the net of {pin} to put a label on")
        (x, y), ang, clear = spot
        refuse_label_on_label(sch.text, name, x, y)
        sch.insert(SC._label_block("local", name, x, y, ang))
        taken[name.casefold()] = root
        added[root] = name
        out.append({"pin": pin, "net": name, "added": True, "at": [x, y],
                    **({} if clear else {"overlaps": "no point on this net leaves the label's text clear of "
                                                    "other text, bodies and wires: tidy it (untangle_labels)"})})
    sch.save()
    return out


def _pin_number(sch: SC.Sch, pin: str) -> str:
    """REF.number for a pin given by number or by a name that only one of the part's pins has (U3.SDO)."""
    try:
        return SC._pin_xy(sch, pin)["pin"]
    except KeyError:
        if "." not in pin:
            raise KeyError(f"No pin {pin!r}: give REF.number or REF.name (R1.2, U3.SDO)") from None
        ref, name = pin.rsplit(".", 1)
        hits = [p["pin"] for _, _, t in sch.find_units(ref) for p in SC._pin_positions(sch, t) if p["name"] == name]
        if len(hits) != 1:
            raise KeyError(f"No pin {pin!r}" + (f" (the name fits {hits})" if hits else "")) from None
        return hits[0]


def _nets(path: str) -> dict:
    from .sync import _read_netlist
    return {n["name"]: frozenset(n["nodes"]) for n in _read_netlist(path)[1]}


def _base(name: str) -> str:
    return name.rsplit("/", 1)[-1]


def _cut_at(sch: SC.Sch, pts: set) -> tuple[int, set]:
    """Remove every wire with an end on one of the points, and the local labels, junctions,
    no-connects and power symbols there. A straight wire that something joins along its middle (a
    junction tee or a label) is cut back only to the joint nearest the point, so the rest of the net
    keeps its wire. Returns (items removed, the far ends of the cut wires)."""
    blocks = _blocks(sch.text, ("wire", "label", "no_connect", "junction"))
    joints = [_at(t) for _, _, h, t in blocks if h != "wire" and h != "no_connect"]
    cut, far = [], set()
    for s, e, h, t in blocks:
        if h == "wire":
            ends = [_key(*q) for q in _wire_pts(t)]
            if ends[0] in pts or ends[-1] in pts:
                here, there = (ends[0], ends[-1]) if ends[0] in pts else (ends[-1], ends[0])
                mid = [j for j in joints if len(ends) == 2 and j not in (here, there)
                       and _on_segment(j[0], j[1], here, there, 1e-3)]
                if mid:
                    j = min(mid, key=lambda q: abs(q[0] - here[0]) + abs(q[1] - here[1]))
                    cut.append((s, e, SC._wire([j, there])))
                    far.add(j)  # what remains past the joint may now reach nothing
                    continue
                cut.append((s, e))
                far |= set(ends) - pts
        elif _at(t) in pts:
            cut.append((s, e))
    for s, e, t in sch.placed():
        if _is_power(sch, t) and any(_key(q["x_mm"], q["y_mm"]) in pts for q in SC._pin_positions(sch, t)):
            cut.append((s, e))
    text = sch.text
    for s, e, *keep in sorted(cut, reverse=True):
        text = text[:s] + keep[0] + text[e:] if keep else _cut_line(text, s, e)
    sch.text = text
    return len(cut), far


def _detach(sch: SC.Sch, pin: str) -> tuple[int, int]:
    """Take away what ties `pin` to its net on this sheet (wires ending on it, labels, no-connects,
    junctions and power symbols at its end), then trim back what that leaves hanging: a wire end,
    local label or power symbol that now reaches nothing goes too, wire by wire. Returns how many
    items went, and how many of them were PWR_FLAGs."""
    c = _Conn(sch, by_name=False)
    p, node = _pin_node(c, pin)
    k = _key(p["x_mm"], p["y_mm"])
    power_pins = {n2 for _, n2, pw in c.pins if pw}
    if any(c.kinds[nd] == "pin" and nd != node and nd not in power_pins for nd in c.at.get(k, [])):
        raise ValueError(f"{pin} touches another pin directly; move one of the parts apart first")
    n, frontier = _cut_at(sch, {k})
    seen = set(frontier)
    while frontier:
        c = _Conn(sch, by_name=False)
        power_pins = {n2 for _, n2, pw in c.pins if pw}
        ports = {nd for h, _, _, nd in c.labels if h != "label"}
        loose = set()
        for f in frontier:
            nds = c.at.get(f, [])
            if any((c.kinds[nd] == "pin" and nd not in power_pins) or c.kinds[nd] == "spin" or nd in ports
                   for nd in nds):
                continue  # still ends on something that matters
            if sum(c.kinds[nd] == "wire" for nd in nds) > 1:
                continue  # a bend or a tee: the wire goes on
            if any(_on_segment(f[0], f[1], a, b, 1e-3) and f not in (_key(*a), _key(*b)) for _, a, b in c.wires):
                continue  # rests on another wire's middle
            loose.add(f)
        if not loose:
            break
        m, frontier = _cut_at(sch, loose)
        seen |= frontier
        n += m
    m, flags = _drop_orphans(sch, seen)
    return n + m, flags


def _drop_orphans(sch: SC.Sch, near: set) -> tuple[int, int]:
    """Remove each drawn piece touching `near` that no longer reaches a part's pin, a sheet pin or
    a global / hierarchical label: what is left of a cut net past a tee, such as a power symbol and
    a PWR_FLAG wired only to each other. Returns how many items went, and how many were PWR_FLAGs."""
    c = _Conn(sch, by_name=False)
    power_pins = {nd for _, nd, pw in c.pins if pw}
    ports = {nd for h, _, _, nd in c.labels if h != "label"}
    dead = set()
    for r in {c.find(nd) for k in near for nd in c.at.get(k, [])}:
        pts = {k for k, nds in c.at.items() if any(c.find(nd) == r for nd in nds)}
        nds = {nd for k in pts for nd in c.at[k] if c.find(nd) == r}
        if not any((c.kinds[nd] == "pin" and nd not in power_pins) or c.kinds[nd] == "spin" or nd in ports
                   for nd in nds):
            dead |= pts
    if not dead:
        return 0, 0
    cut, flags = [], 0
    for s, e, h, t in _blocks(sch.text, ("wire", "label", "no_connect", "junction")):
        ends = [_key(*q) for q in _wire_pts(t)] if h == "wire" else [_at(t)]
        if ends[0] in dead and ends[-1] in dead:
            cut.append((s, e))
    for s, e, t in sch.placed():
        if _is_power(sch, t) and any(_key(q["x_mm"], q["y_mm"]) in dead for q in SC._pin_positions(sch, t)):
            cut.append((s, e))
            flags += SC._prop(t, "Value") == "PWR_FLAG"
    text = sch.text
    for s, e in sorted(cut, reverse=True):
        text = _cut_line(text, s, e)
    sch.text = text
    return len(cut), flags


def _at(t):
    at = S.first(t, "at")
    return _key(at[1], at[2])


def _named(net: str) -> bool:
    """A name someone gave (a label or power symbol), not one KiCad made up from a pin."""
    return not net.startswith(("Net-(", "unconnected-"))


def _power_names(sch: SC.Sch) -> set:
    return {SC._prop(t, "Value") for _, _, t in sch.placed() if _is_power(sch, t)} - {"PWR_FLAG"}


def _label_pin_clear(path: str, pin: str, name: str, kind: str) -> dict:
    """label_pin with the shortest stub (2.54 mm steps) whose wire and label touch nothing else:
    no pin, wire end, junction or label on the stub, and its end on no other wire. A stub onto
    what detaching left behind (a power symbol past a tee, say) would join the two nets."""
    sch = SC.Sch(path)
    c = _Conn(sch, by_name=False)
    p, _ = _pin_node(c, pin)
    x, y = p["x_mm"], p["y_mm"]
    ox, oy = (round(v) for v in p["outward"])
    for steps in range(1, 6):
        end = _key(x + ox * 2.54 * steps, y + oy * 2.54 * steps)
        on_stub = [k for k in c.at if k != _key(x, y) and _on_segment(k[0], k[1], (x, y), end, 1e-3)]
        if not on_stub and not any(_on_segment(end[0], end[1], a, b, 1e-3) for _, a, b in c.wires):
            return SC.label_pin(path, pin, name, kind=kind, stub_mm=2.54 * steps)
    raise ValueError(f"No clear room beside {pin} for a {name} label: move what is drawn there first")


@mcp.tool()
def reconnect_pin(schematic_path: str, pin: str, net: str) -> dict:
    """Move one pin from its net to another (or to a new net of that name): what ties it to the old
    net on this sheet is removed, the rest of the old net stays joined (labelled where taking the pin
    out would split it), and the pin is attached to `net` with a label, or a power symbol for a power
    net. net: the name as KiCad shows it ('/I2C_SDA', '+3V3') or bare ('I2C_SDA'). Checked against
    kicad-cli's netlist: only this pin may change nets; otherwise the file is left as it was and an
    error says what went wrong. Sync the board afterwards (sync_pcb_from_schematic) and reroute."""
    _text(pin, "pin", 100)
    _text(net, "net", 200)
    sch = _sch(schematic_path)
    path = str(sch.path)
    original = sch.text
    pin = _pin_number(sch, pin)
    node = tuple(pin.rsplit(".", 1))
    before = _nets(path)
    old = next(n for n, ns in before.items() if node in ns)
    target = next((n for n in before if n == net), None)
    if target is None and "/" in net.lstrip("/"):  # a sheet path names one existing net, exactly
        raise ValueError(f"No net {net!r}. A new net's name has no '/'.")
    target = target or next((n for n in before if _base(n) == net.lstrip("/")), None)
    tname = _base(target) if target else net.lstrip("/")
    if target == old or (target is None and _base(old) == tname):
        return {"pin": pin, "from": old, "to": old, "changed": False}
    if target is not None and not _named(tname):  # Net-(D1-K): it gets a name of its own first
        tname = "N_{}_{}".format(*sorted(before[target])[0])
    _name_ok(tname)
    power = tname in _power_names(sch) or any(tname in _power_names(SC.Sch(str(f)))
                                               for f in sch.path.parent.glob("*.kicad_sch"))
    try:
        removed, flags = _detach(sch, pin)
        sch.save()
        # the old net, split by taking the pin out: name every piece the same so it stays one net
        retied = []
        rest = before[old] - {node}
        mid = _nets(path)
        pieces = [ns for ns in mid.values() if ns & rest]
        if len(pieces) > 1:
            oname = _base(old)
            if not _named(oname):  # named after a pin that stays on it
                oname = "N_{}_{}".format(*sorted(rest)[0])
            retied = [".".join(sorted(ns & rest)[0]) for ns in pieces]
            if oname in _power_names(SC.Sch(path)):
                for q in retied:
                    SC.connect_power(path, q, oname)
            else:
                name_nets(path, {q: oname for q in retied}, join=True)
        if flags and rest:  # the old net's PWR_FLAG went with the pin's branch: the net keeps one
            SC.add_power_flag(path, ".".join(sorted(rest)[0]))
        if power:
            SC.connect_power(path, pin, tname)
            how = "power"
        else:
            if target is not None:
                others = sorted(before[target])
                here = {p["pin"] for _, _, t in SC.Sch(path).placed() for p in SC._pin_positions(SC.Sch(path), t)}
                on_sheet = [q for q in others if f"{q[0]}.{q[1]}" in here]
                sch2 = SC.Sch(path)
                glob = any(t[1] == tname for _, _, h, t in _blocks(sch2.text, ("global_label",)))
                if not glob:
                    if not on_sheet:
                        raise ValueError(f"{target} has no pin on this sheet and no global label to join")
                    name_net(path, ".".join(on_sheet[0]), tname)
            else:
                glob = False
            _label_pin_clear(path, pin, tname, "global" if glob else "local")
            how = "label"
        after = _nets(path)
        want = {ns - {node} for ns in before.values()} - {frozenset()}
        got_ns = next(ns for ns in after.values() if node in ns)
        got = {ns - {node} for ns in after.values()} - {frozenset()}
        joined = got_ns - {node}
        ok = got == want and (joined == (before[target] if target else frozenset()))
        if not ok:
            raise RuntimeError(f"moving {pin} to {net} changed other nets "
                               f"(now with {sorted(joined)[:6]}); the schematic is unchanged")
    except Exception:
        sch.path.write_text(original, encoding="utf-8")
        raise
    new = next(n for n, ns in after.items() if node in ns)
    return {"pin": pin, "from": old, "to": new, "changed": True, "items_removed": removed,
            "retied": retied, "attached_by": how}
