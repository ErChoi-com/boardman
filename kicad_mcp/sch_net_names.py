"""Every name each net of a schematic carries: labels, power symbols and sheet pins.

KiCad's ERC reports two names per net at most (multiple_net_names): global labels GA and GB joined
on a net that also has a local label LED_A give one warning, about one pair. net_names lists all of
them, per net of the whole project, so that a check can fail on any two of the same kind.

Which pins make a net is KiCad's own answer (kicad-cli's netlist). This module only finds, for each
label, power symbol and sheet pin, the net it is on: through a pin wired to it on its sheet, or,
where the wires it is on reach no pin, through another item of the same name (a local or
hierarchical label of that text in the same copy of the sheet, a global label or power symbol of
that text anywhere, the sheet pin of a hierarchical label's name one level up). A name whose net
cannot be told that way is listed under "unplaced" instead of being guessed: wires that reach pins
of two of KiCad's nets (this reading and KiCad disagree there, as at bus entries), and names that
reach a net only through a bus.
"""
from __future__ import annotations

from pathlib import Path

from . import hierarchy as H
from . import schematic as SC
from . import sexpr as S

_KIND = {"label": "local", "global_label": "global", "hierarchical_label": "hierarchical"}


class _NoBusEntries:
    """A sheet as _Conn reads it, without its bus entries: _Conn joins the two entries that end on
    one point of a bus, and KiCad keeps their nets apart. A name that reaches its net only through
    a bus is then on no pin here and is listed as unplaced."""

    def __init__(self, sch):
        self._sch = sch
        self.tree = [t for t in sch.tree if not (isinstance(t, list) and t and t[0] == "bus_entry")]

    def __getattr__(self, name):
        return getattr(self._sch, name)


def _instance_ref(sym, path: str) -> str:
    """The reference of this symbol in the sheet copy `path` (its stored one where none is given)."""
    for inst in S.find(S.first(sym, "instances") or [], "project"):
        for p in S.find(inst, "path"):
            r = S.first(p, "reference")
            if str(p[1]).rstrip("/") == path.rstrip("/") and r:
                return str(r[1])
    return SC._prop(sym, "Reference") or ""


def net_names(schematic_path: str) -> dict:
    """{"nets": [{"net": KiCad's name, "pins": [...], "names": [{"kind": "local" | "global" |
    "hierarchical" | "power" | "sheet_pin", "name", "sheet": file, "path": the copy of the sheet,
    "at": [x, y]}]}], "unplaced": [the same name entries, each with "why"]}: every net of KiCad's
    netlist with every label, power symbol and sheet pin found on it, however many there are."""
    from .sch_project_more import _Conn
    from .sync import _read_netlist

    root = Path(H.project_root(schematic_path)).resolve()
    netlist = _read_netlist(str(root))[1]
    net_of = {f"{ref}.{pin}": n["name"] for n in netlist for ref, pin in n["nodes"]}

    groups: dict = {}       # (path, wire group) -> {"pins": set of KiCad nets, "names": [entries]}
    by_name: dict = {}      # name key -> [group keys]
    asking: dict = {}       # group key -> [name keys it may take its net from without lending its own]
    cache: dict = {}

    def walk(file: Path, path: str, seen: tuple):
        if file in seen or not file.exists():
            return
        if file not in cache:
            sch = SC.Sch(str(file))
            cache[file] = (sch, _Conn(_NoBusEntries(sch), by_name=False), H.sheet_blocks(sch.text))
        sch, c, blocks = cache[file]

        def grp(node):
            return groups.setdefault((path, c.find(node)), {"nets": set(), "names": []})

        def name(node, kind, text, at, *keys, asks=()):
            e = {"kind": kind, "name": text, "sheet": file.name, "path": path, "at": [at[0], at[1]]}
            grp(node)["names"].append(e)
            for k in keys:
                by_name.setdefault(k, []).append((path, c.find(node)))
            for k in asks:
                asking.setdefault((path, c.find(node)), []).append(k)

        for head, text, key, node in c.labels:
            kind = _KIND[head]
            # KiCad joins a local or hierarchical label with a global label or power symbol of its text;
            # two local labels of one text on different sheets stay apart, so a local label only ASKS
            # the global names and is not one of them
            if kind == "global":
                name(node, kind, text, key, ("global", text))
            else:
                name(node, kind, text, key, ("sheet", path, text), asks=[("global", text)])
        pins = iter(c.pins)
        for _, _, sym in sch.placed():
            try:
                n = len(SC._pin_positions(sch, sym))
            except KeyError:
                continue                       # _Conn left this symbol out as well
            ref = _instance_ref(sym, path)
            for _ in range(n):
                pin, node, power = next(pins)
                num = pin["pin"].rpartition(".")[2]
                if not power:
                    if f"{ref}.{num}" in net_of:
                        grp(node)["nets"].add(net_of[f"{ref}.{num}"])
                    continue
                value = SC._prop(sym, "Value") or ""
                if value != "PWR_FLAG" and not str(S.first(sym, "lib_id")[1]).endswith(":PWR_FLAG"):
                    name(node, "power", value, (pin["x_mm"], pin["y_mm"]), ("global", value))
        for node, kind in c.kinds.items():
            if kind == "spin":
                block_name, _, pin_name = node[2].partition(".")
                b = next((b for b in blocks if b["name"] == block_name), None)
                sp = next((p for p in (b or {}).get("pins", []) if p["name"] == pin_name), None)
                if sp:
                    name(node, "sheet_pin", pin_name, (sp["x_mm"], sp["y_mm"]),
                         ("sheet", f"{path.rstrip('/')}/{b['uuid']}", pin_name))
        for b in blocks:
            if b.get("file"):
                walk((file.parent / b["file"]).resolve(), f"{path.rstrip('/')}/{b['uuid']}", seen + (file,))

    root_uuid = S.first(SC.Sch(str(root)).tree, "uuid")
    walk(root, "/" + (str(root_uuid[1]) if root_uuid else ""), ())

    # the net of each wire group: its pins' net; a group without pins asks the groups that share a name with it
    net_at: dict = {}
    unsure = set()
    for k, g in groups.items():
        if len(g["nets"]) == 1:
            net_at[k] = next(iter(g["nets"]))
        elif len(g["nets"]) > 1:
            unsure.add(k)
    partner: dict = {}
    for keys in by_name.values():
        for k in keys:
            partner.setdefault(k, set()).update(keys)
    for k, names in asking.items():
        for nm in names:
            partner.setdefault(k, set()).update(by_name.get(nm, ()))
    changed = True
    while changed:
        changed = False
        for k in groups:
            if k in net_at or k in unsure:
                continue
            found = {net_at[p] for p in partner.get(k, ()) if p in net_at}
            if len(found) == 1:
                net_at[k] = found.pop()
                changed = True
            elif len(found) > 1:
                unsure.add(k)
                changed = True

    nets = {n["name"]: {"net": n["name"], "pins": sorted(f"{r}.{p}" for r, p in n["nodes"] if not r.startswith("#")),
                        "names": []} for n in netlist}
    unplaced = []
    for k, g in groups.items():
        for e in g["names"]:
            if k in net_at:
                nets[net_at[k]]["names"].append(e)
            else:
                why = (f"its wires reach pins of {len(g['nets'])} of KiCad's nets" if len(g["nets"]) > 1 else
                       "items of its name are on different nets" if k in unsure else "it reaches no pin")
                unplaced.append({**e, "why": why})
    order = lambda e: (e["kind"], e["name"], e["sheet"], e["path"], e["at"])  # noqa: E731
    for n in nets.values():
        n["names"].sort(key=order)
    return {"nets": sorted(nets.values(), key=lambda n: n["net"]), "unplaced": sorted(unplaced, key=order)}


def names_of_one_kind(schematic_path: str) -> list[dict]:
    """The nets that carry two or more DIFFERENT names of one kind: {"net", "kind", "names"}.
    Global labels and power symbols count over the whole project; local labels and hierarchical
    labels within one copy of one sheet (a port called VOUT in one sheet wired to VIN of another is
    ordinary, as is a port renamed one level up). Sheet pins are never counted: the label inside
    the sheet is. Names listed as unplaced by net_names are not judged."""
    out = []
    for n in net_names(schematic_path)["nets"]:
        kinds: dict = {}
        for e in n["names"]:
            if e["kind"] == "sheet_pin":
                continue
            scope = e["path"] if e["kind"] in ("local", "hierarchical") else ""
            kinds.setdefault((e["kind"], scope), set()).add(e["name"].replace("{slash}", "/"))   # one name, two spellings
        seen = set()
        for (kind, _), vals in sorted(kinds.items()):
            if len(vals) > 1 and (kind, tuple(sorted(vals))) not in seen:
                seen.add((kind, tuple(sorted(vals))))
                out.append({"net": n["net"], "kind": kind, "names": sorted(vals)})
    return out
