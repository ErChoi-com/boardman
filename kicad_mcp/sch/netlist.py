"""The schematic's netlist, as kicad-cli exports it: the one place that reads it.

read() gives it as KiCad lists it, for the board and the schematic tools. parts_and_nets() is the same netlist
keyed by reference and net name, with each pin's name, type and net, for the checks and the simulation."""
from __future__ import annotations

import copy
import re
import tempfile
from pathlib import Path

from ..app import cli
from ..kicad import sexpr as S
from ..kicad.files import read_text
from .sheets import MADE_FROM, project_root, tree

_STD_FIELDS = {"Reference", "Value", "Footprint", "Datasheet", "Description"}
FLAGS = {"exclude_from_bom", "exclude_from_pos_files", "dnp"}      # what read() tells of a part under "flags", where set
_CACHE: dict = {}


def _export(schematic_path: str) -> list:
    """The netlist of the whole project (a sub-sheet alone has no complete one), parsed."""
    with tempfile.TemporaryDirectory(prefix="kicad_net_") as tmp:
        out = Path(tmp) / "net.net"
        cli("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(project_root(schematic_path)))
        return S.parse(out.read_text(encoding="utf-8"))


def _text(node, *path: str, missing=""):
    """The value at the end of a path of heads: _text(comp, 'libsource', 'lib')."""
    for head in path:
        node = S.first(node, head) if node else None
    return node[1] if node else missing


def _need(node, head: str) -> str:
    """A value no netlist may lack: a part, net or pin without its name must fail, not become the part ''."""
    if (found := S.first(node, head)) is None:
        raise ValueError(f"kicad-cli's netlist has a {node[0]} without its {head}")
    return found[1]


def _fields(comp) -> dict[str, str]:
    return {_text(f, "name"): (f[2] if len(f) > 2 else "")
            for f in S.walk(S.first(comp, "fields") or [], "field") if S.first(f, "name")}


def _properties(comp) -> dict[str, str]:
    """{name: value} of the component's flags and sheet facts (dnp, exclude_from_bom, Sheetfile). Its own only:
    KiCad 10 also lists what each assembly variant overrides, deeper in the component."""
    return {_text(p, "name"): _text(p, "value") for p in S.find(comp, "property") if S.first(p, "name")}


def read(schematic_path: str) -> tuple[list[dict], list[dict]]:
    """(components, nets [{name, nodes: [(ref, pin)], pins: {(ref, pin): (its function, its type)}}]) in KiCad's order."""
    nl = _export(schematic_path)
    comps = []
    for c in S.walk(S.first(nl, "components"), "comp"):
        prop = _properties(c)
        comps.append({
            "ref": _need(c, "ref"), "value": _text(c, "value"), "datasheet": _text(c, "datasheet"),
            "description": _text(c, "description"), "flags": prop.keys() & FLAGS,
            "footprint": _text(c, "footprint"), "uuid": _text(c, "tstamps", missing=None),
            "sheet_tstamps": _text(c, "sheetpath", "tstamps", missing="/"),
            "sheet_names": _text(c, "sheetpath", "names", missing="/"),
            "sheet_file": prop.get("Sheetfile", ""),
            "fields": {k: v for k, v in _fields(c).items() if k not in _STD_FIELDS}})
    nets = []
    for n in S.walk(S.first(nl, "nets"), "net"):
        pins = [((_need(nd, "ref"), _need(nd, "pin")), (_text(nd, "pinfunction"), _text(nd, "pintype"))) for nd in S.find(n, "node")]
        nets.append({"name": _need(n, "name"), "nodes": [at for at, _ in pins], "pins": dict(pins)})
    return comps, nets


def _drawn_longer(nl) -> dict[str, str]:
    """{library id: the one it was made from} of the netlist's symbols that are longer copies (symbol_stretch): the checks
    judge a part by its library, and such a chip is still the chip it was."""
    return {f"{_text(p, 'lib')}:{_text(p, 'part')}": made for p in S.walk(S.first(nl, "libparts") or [], "libpart")
            if (made := _fields(p).get(MADE_FROM))}


def _parts_and_nets(schematic_path: str) -> tuple[dict, dict]:
    nl = _export(schematic_path)
    longer = _drawn_longer(nl)
    parts, nets = {}, {}
    for c in S.walk(S.first(nl, "components"), "comp"):
        lib, part = _text(c, "libsource", "lib", missing=None), _text(c, "libsource", "part", missing=None)
        full = f"{lib}:{part}" if lib is not None and part is not None else ""
        parts[_need(c, "ref")] = {
            "lib": longer.get(full, full), "value": _text(c, "value"),
            "footprint": _text(c, "footprint"), "fields": _fields(c),
            "description": _text(c, "libsource", "description"), "dnp": "dnp" in _properties(c)}
    for n in S.walk(S.first(nl, "nets"), "net"):
        net = _need(n, "name")
        nets[net] = []
        for nd in S.find(n, "node"):
            ref, pin, kind = _need(nd, "ref"), _need(nd, "pin"), _text(nd, "pintype")
            nets[net].append((ref, pin, kind))
            if ref not in parts:
                continue
            fn = str(_text(nd, "pinfunction"))
            parts[ref].setdefault("pins", {})[str(pin)] = {     # every pin: its name, electrical type and net
                "name": re.sub(rf"_{re.escape(str(pin))}$", "", fn),    # KiCad writes a shared name as NAME_<pin>
                "type": str(kind).split("+")[0], "net": net.lstrip("/")}
            if S.first(nd, "pinfunction"):      # pin names (A, K, ...) per part, for pins SPICE needs in order
                parts[ref].setdefault("pinfn", {})[re.sub(r"_\d+$", "", fn).upper()] = net
    return parts, nets


def parts_and_nets(schematic_path: str, fresh: bool = False) -> tuple[dict, dict]:
    """Parts {ref: {lib, value, footprint, fields, description (the symbol's), dnp, pins, pinfn}} and nets {name: [(ref, pin, type)]}.
    Kept until a sheet file of the project changes, or read anew with fresh. Each caller gets its own copy: a
    check that adds or edits a part must not change the next check's board."""
    if fresh:
        return _parts_and_nets(schematic_path)
    root = Path(project_root(schematic_path))
    if not root.exists():
        raise FileNotFoundError(f"No schematic at {schematic_path}")
    try:
        files = {s["file"] for s in tree(root)}
    except ValueError:   # a hand-written sheet with no uuid: every sheet file beside the root instead
        files = set(root.parent.glob("*.kicad_sch"))
    key = (str(root), tuple(sorted({(str(f), f.stat().st_mtime_ns if f.exists() else 0) for f in files})))
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = _parts_and_nets(str(root))
    return copy.deepcopy(_CACHE[key])


def pin_alternates(schematic_path: str, lib_id: str) -> dict[str, set[str]]:
    """pin number -> alternate function names of lib_id's embedded symbol in the project."""
    out: dict = {}
    for f in sorted(Path(project_root(schematic_path)).parent.glob("*.kicad_sch")):
        text = read_text(f)
        i = text.find(f'(symbol "{lib_id}"')
        if i < 0 and (note := text.find(f'(property "{MADE_FROM}" "{lib_id}"')) >= 0:
            i = text.rfind("(symbol ", 0, note)     # drawn longer
        if i < 0:
            continue
        node = S.parse(text[i:S.block_end(text, i)])
        for pin in S.walk(node, "pin"):
            num = S.first(pin, "number")
            if num:
                out.setdefault(str(num[1]), set()).update(str(a[1]) for a in S.find(pin, "alternate"))
        if out:
            return out
    return out
