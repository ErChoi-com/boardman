"""Every name each net of a schematic carries: labels, power symbols and sheet pins.

KiCad's ERC reports two names per net at most (multiple_net_names): global labels GA and GB joined
on a net that also has a local label LED_A give one warning, about one pair. net_names lists all of
them, per net of the whole project, so that a check can fail on any two of the same kind.

The connectivity is this server's own reading of the files (sch_project_more._Conn per sheet, then
joined across the hierarchy: global labels and power symbols by name everywhere, local and
hierarchical labels by name within one sheet instance (one name space, as in KiCad), a sheet pin with the hierarchical label of
its name inside that sheet). KiCad's own name of each net comes from kicad-cli's netlist through
the net's pins. Bus members are not expanded: a name that reaches a net only through a bus is not
listed.
"""
from __future__ import annotations

from pathlib import Path

from . import hierarchy as H
from . import schematic as SC
from . import sexpr as S

_KIND = {"label": "local", "global_label": "global", "hierarchical_label": "hierarchical"}


def _instance_refs(sch: SC.Sch, path: str) -> dict:
    """Default reference -> reference in the sheet instance `path` (the same where there is none)."""
    out = {}
    for _, _, sym in sch.placed():
        ref = SC._prop(sym, "Reference") or ""
        for inst in S.find(S.first(sym, "instances") or [], "project"):
            for p in S.find(inst, "path"):
                r = S.first(p, "reference")
                if str(p[1]).rstrip("/") == path.rstrip("/") and r:
                    out[ref] = str(r[1])
    return out


def net_names(schematic_path: str) -> list[dict]:
    """One entry per net of the project that has a name or a pin:
    {"net": KiCad's name for it (None when none of its pins is in KiCad's netlist),
     "names": [{"kind": "local" | "global" | "hierarchical" | "power" | "sheet_pin", "name", "sheet", "at"}],
     "pins": ["R1.2", ...]}
    with every label, power symbol and sheet pin on the net, however many there are. `sheet` is the
    file the name is drawn in; one label on a sheet used twice is listed once per use."""
    from .sch_project_more import _Conn
    from .sync import _read_netlist

    root = Path(H.project_root(schematic_path))
    parent: dict = {}

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    names, pins = [], []          # (group node, entry)
    cache: dict = {}

    def walk(file: Path, path: str, seen: tuple):
        if file in seen or not file.exists():
            return
        if file not in cache:
            sch = SC.Sch(str(file))
            cache[file] = (sch, _Conn(sch, by_name=False), H.sheet_blocks(sch.text))
        sch, c, blocks = cache[file]
        refs = _instance_refs(sch, path)
        values = {SC._prop(sym, "Reference") or "": SC._prop(sym, "Value") or "" for _, _, sym in sch.placed()}
        g = lambda node: ("G", path, c.find(node))  # noqa: E731
        for head, text, key, node in c.labels:
            kind = _KIND[head]
            names.append((g(node), {"kind": kind, "name": text, "sheet": file.name, "at": [key[0], key[1]]}))
            union(g(node), ("NAME", "global", text) if kind == "global" else ("NAME", path, text))
        for pin, node, power in c.pins:
            ref, _, num = pin["pin"].rpartition(".")
            if power:
                value = values.get(ref, "")
                if ref.startswith("#FLG") or value == "PWR_FLAG":   # a flag names nothing
                    continue
                names.append((g(node), {"kind": "power", "name": value, "sheet": file.name,
                                        "at": [pin["x_mm"], pin["y_mm"]]}))
            else:
                pins.append((g(node), f"{refs.get(ref, ref)}.{num}"))
        for node, kind in c.kinds.items():
            if kind == "spin":
                block_name, _, pin_name = node[2].partition(".")
                b = next((b for b in blocks if b["name"] == block_name), None)
                if b is None:
                    continue
                sp = next(p for p in b["pins"] if p["name"] == pin_name)
                names.append((g(node), {"kind": "sheet_pin", "name": pin_name, "sheet": file.name,
                                        "at": [sp["x_mm"], sp["y_mm"]]}))
                union(g(node), ("NAME", f"{path.rstrip('/')}/{b['uuid']}", pin_name))
        for b in blocks:
            if b.get("file"):
                walk((file.parent / b["file"]).resolve(), f"{path.rstrip('/')}/{b['uuid']}", seen + (file,))

    root_uuid = S.first(SC.Sch(str(root)).tree, "uuid")
    walk(root.resolve(), "/" + (str(root_uuid[1]) if root_uuid else ""), ())
    return _finish(names, pins, find, union, cache, _read_netlist(str(root))[1])


def _finish(names, pins, find, union, cache, netlist) -> list[dict]:
    for grp, e in names:
        if e["kind"] == "power":
            union(grp, ("NAME", "global", e["name"]))
    kicad = {f"{ref}.{pin}": n["name"] for n in netlist for ref, pin in n["nodes"]}
    nets: dict = {}
    for grp, e in names:
        nets.setdefault(find(grp), {"net": None, "names": [], "pins": []})["names"].append(e)
    for grp, p in pins:
        nets.setdefault(find(grp), {"net": None, "names": [], "pins": []})["pins"].append(p)
    out = []
    for n in nets.values():
        n["pins"] = sorted(set(n["pins"]))
        n["net"] = next((kicad[p] for p in n["pins"] if p in kicad), None)
        n["names"].sort(key=lambda e: (e["kind"], e["name"], e["sheet"], e["at"]))
        out.append(n)
    return sorted(out, key=lambda n: (n["net"] is None, n["net"] or "", n["pins"]))


def names_of_one_kind(schematic_path: str) -> list[dict]:
    """The nets that carry two or more DIFFERENT names of one kind (two global labels, two power
    symbols, two local labels of one sheet ...): {"net", "kind", "names": [...]}. A sheet pin and the
    hierarchical label of its name are one name, as are the same name drawn twice."""
    out = []
    for n in net_names(schematic_path):
        kinds: dict = {}
        for e in n["names"]:
            kind = "hierarchical" if e["kind"] == "sheet_pin" else e["kind"]
            scope = e["sheet"] if kind == "local" else ""
            kinds.setdefault((kind, scope), set()).add(e["name"])
        for (kind, _), vals in sorted(kinds.items()):
            if len(vals) > 1:
                out.append({"net": n["net"], "kind": kind, "names": sorted(vals)})
    return out
