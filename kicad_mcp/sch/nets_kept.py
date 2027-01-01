"""Did a new drawing of a sheet keep its nets? Asked of KiCad's own netlist and of a second reading of the file
(sch_tidy's), before anything of the new drawing is on the disk.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from . import sch_tidy as T
from .sheets import project_root, tree
from ..app import cli
from ..kicad import sexpr as S
from ..kicad.files import held_back, read_text


def kicad_nets(name: str, text: str) -> list[tuple[str, frozenset]]:
    """(name, {'REF.PIN'}) of each net of this one sheet, by kicad-cli."""
    with tempfile.TemporaryDirectory(prefix="kicad_net_") as tmp:
        sheet, out = Path(tmp) / name, Path(tmp) / "net.net"
        sheet.write_text(text, encoding="utf-8")
        cli("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(sheet))
        tree = S.parse(out.read_text(encoding="utf-8"))
    return [(str(S.first(n, "name")[1]), frozenset(f"{S.first(d, 'ref')[1]}.{S.first(d, 'pin')[1]}" for d in S.find(n, "node")))
            for n in S.walk(S.first(tree, "nets"), "net")]


def project_nets(path) -> dict[str, frozenset]:
    """{name: {'REF.PIN'}} of the whole project that a sheet belongs to, by kicad-cli, with what held_back() keeps already in."""
    root = project_root(path)
    files = {n["file"] for n in tree(root)} | {Path(path).resolve()}
    top = Path(os.path.commonpath([f.parent for f in files]))
    with tempfile.TemporaryDirectory(prefix="kicad_net_") as tmp:
        for f in files:
            if f.exists():
                copy = Path(tmp) / f.relative_to(top)
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy.write_text(read_text(f), encoding="utf-8")
        if (pro := root.with_suffix(".kicad_pro")).is_file():
            shutil.copy2(pro, Path(tmp) / pro.relative_to(top))
        out = Path(tmp) / "net.net"
        cli("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(Path(tmp) / root.relative_to(top)))
        nets = S.parse(out.read_text(encoding="utf-8"))
    return {str(S.first(n, "name")[1]): frozenset(f"{S.first(d, 'ref')[1]}.{S.first(d, 'pin')[1]}" for d in S.find(n, "node"))
            for n in S.walk(S.first(nets, "nets"), "net")}


@contextmanager
def nets_must_stay(path, doing: str):
    """For a tool that only changes how a sheet looks: what is done inside is written when KiCad reads the same nets from it, and taken back with an error
    that names the first pins otherwise."""
    before = project_nets(path)
    with held_back():
        yield
        after = project_nets(path)
        was, now = ({pins for pins in nets.values() if len(pins) > 1} for nets in (before, after))
        names = {n for nets in (before, after) for n in nets if before.get(n) != after.get(n) and not n.startswith(("Net-(", "unconnected-("))}
        if was != now or names:
            gone = sorted(was - now, key=lambda g: (len(g), sorted(g)))
            say = f"the connection of {', '.join(sorted(gone[0])[:4])}" if gone else f"the net {sorted(names)[0]}" if names else \
                f"{', '.join(sorted(min(now - was, key=len))[:4])}, which are not connected"
            raise ValueError(f"{doing} would change {say} ({len(was ^ now) or len(names)} nets in all); nothing was written")


def joins(sch) -> set[tuple] | None:
    """{(pins, names that reach other sheets)} of one sheet as drawn, by this package's own reading (no kicad-cli); None when it can't be read."""
    try:
        nets, named = T._partition(T._scan_text(sch))
    except (ValueError, KeyError, TypeError, IndexError):
        return None
    names = dict(named)
    return {(pins, names.get(pins, frozenset())) for pins in nets} | {x for x in named if not x[0]}


def unlike(before, after) -> tuple[str, dict]:
    """(what an edit that should leave a sheet's nets alone did to them, as 'cut A from B' or 'join A to B', or ''; {pin: what it is
    now on} of the pins that had no connection and have one)."""
    if before is None or after is None or before == after:
        return "", {}
    now = {q: (pins, names) for pins, names in after for q in pins}
    was = {q: (pins, names) for pins, names in before for q in pins}
    alone = {q for q, (pins, names) in was.items() if len(pins) == 1 and not names}
    said = {}
    for q, (pins, names) in sorted(was.items()):
        got, called = now.get(q, (frozenset(), frozenset()))
        if gone := sorted(pins - got):
            return f"cut {q} from {gone[0]}", {}
        if gone := sorted(names - called):
            return f"cut {q} from {gone[0][1]}", {}
        if q in alone:
            if got != pins or called:
                said[q] = sorted(got - {q})[:8] or sorted(n for _, n in called)
            continue
        if more := sorted(got - pins - alone):
            return f"join {q} to {more[0]}", {}
        if more := sorted(called - names):
            return f"join {q} to {more[0][1]}", {}
    return "", said


def _own_joins(scan) -> list[tuple]:
    """What is joined with nothing drawn: a part's own pins on one point, and hidden supply pins, by their name."""
    at, named = defaultdict(list), defaultdict(list)
    for p in scan.parts:
        if p.power:
            continue
        for pin in p.pins:
            at[(p.i, pin["lx"], pin["ly"])].append(f"{p.ref}.{pin['number']}")
        for pin in T.SC._lib_pins(p.lib, p.unit):
            if pin["hidden"] and pin["type"] == "power_in":
                named[pin["name"]].append(f"{p.ref}.{pin['number']}")
    return [(None, pins) for pins in at.values()] + list(named.items())


def check(path, text: str, nets: dict, rails: dict, ports: list) -> None:
    """Raise unless the sheet's text makes exactly the nets, the rails and the port labels [(kind, name, shape, pin)]
    asked for. Names join: a net, a rail and a port label of one name are one net (KiCad's rule on one sheet)."""
    scan = T._scan_text(T._sch_from_text(path, text))
    count: dict = defaultdict(int)
    for p in scan.parts:
        for n in {pin["number"] for pin in p.pins} if not p.power else ():
            count[f"{p.ref}.{n}"] += 1
    pins = {q for q, n in count.items() if not q.startswith("?") and "?." not in q}
    uf, asked = T._UF(), {}
    for what, groups in (("net", nets), ("rail", rails), ("port label", {})):
        for name, ps in groups.items():
            for q in ps:
                uf.union(q, ("name", name))
                asked[q] = f"{what} {name}"
    for kind, name, _, q in ports:
        uf.union(q, ("name", name))
    for name, ps in _own_joins(scan):
        for q in ps[1:] if name is None else ps:
            uf.union(q, ps[0] if name is None else ("name", name))

    def say(q):
        return f"{q} ({asked[q]})" if q in asked else f"{q} (on no net that was asked for)"
    of = defaultdict(set)
    for q in pins:
        of[uf.find(q)].add(q)
    for group in of.values():       # what was asked for contradicts itself: no drawing can hold it
        kinds = sorted({asked[q] for q in group if q in asked})
        if len({k.split(" ", 1)[1] for k in kinds}) > 1:
            q, r = (min(x for x in group if asked.get(x) == k) for k in kinds[:2])
            raise ValueError(f"{say(q)} and {say(r)} are one net by a port label or by the part's own pins; nothing was written")
    want = {q: g for g in of.values() for q in g}
    mine, ends = T._partition(scan)
    drawn = {q: q for q in pins} | {f"{q.rpartition('.')[0]}.{n}": q for q in pins for n in S.one_by_one(q.rpartition(".")[2])}
    kicad = [frozenset(drawn.get(q, q) for q in g) for _, g in kicad_nets(Path(path).name, text)]      # [1,15,38] of the symbol is three there
    listed = {q for g in kicad for q in g}      # not a part kept off the board, say
    for got in [*kicad, *(g for g in mine if not g & listed)]:
        got = got & pins
        for q in sorted(got):
            if extra := sorted(got - want[q]):
                raise RuntimeError(f"the drawing would join {say(q)} to {say(extra[0])}; nothing was written. "
                                   "This is a fault of the layout: other spacings (block_gap, pin_lane) may avoid it")
            if lost := sorted(want[q] - got):
                raise RuntimeError(f"the drawing would part {say(q)} from {say(lost[0])}; nothing was written. "
                                   "This is a fault of the layout: other spacings (block_gap, pin_lane) may avoid it")
    drawn = {(kind_name, q) for g, names in ends for kind_name in names for q in g}
    for kind, name, _, q in ports:
        if (("G" if kind == "global" else "H", name), q) not in drawn:
            raise RuntimeError(f"the {kind} label {name!r} would no longer be on {q}; nothing was written")
    for rail, ps in rails.items():
        if miss := [q for q in ps if (("G", rail), q) not in drawn]:
            raise RuntimeError(f"{miss[0]} would not be on the rail {rail}; nothing was written")
