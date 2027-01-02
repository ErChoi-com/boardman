"""The schematic's netlist, as kicad-cli exports it: the one place that reads it.

read() gives it as KiCad lists it, for the board and the schematic tools. parts_and_nets() is the same netlist
keyed by reference and net name, with each pin's name, type and net, for the checks and the simulation. KiCad is asked once
for each: a check of the whole board wants the same netlist some ten times."""
from __future__ import annotations

import pickle
import re
import tempfile
from pathlib import Path

from ..app import cli
from ..kicad import sexpr as S
from ..kicad.files import read_text
from .sheets import MADE_FROM, project_root, tree

_STD_FIELDS = {"Reference", "Value", "Footprint", "Datasheet", "Description"}
FLAGS = {"exclude_from_bom", "exclude_from_pos_files", "dnp"}      # what read() tells of a part under "flags", where set
_SIM_LIBRARY = re.compile(r'\(property "Sim\.Library" "([^"]+)"')
_CACHE: dict = {}           # what was asked -> (the state of every file it came from, the answer)


def _kept(what, schematic_path, get):
    """get(the project's root sheet), or what it gave before: while none of the project's sheets has changed since, nor its
    settings (a text variable can stand in any field), nor a file of models that a part names."""
    root = Path(project_root(schematic_path))
    if not root.exists():
        raise FileNotFoundError(f"No schematic at {schematic_path}")
    try:
        files = {s["file"] for s in tree(root)}
    except ValueError:   # a hand-written sheet with no uuid: every sheet file beside the root instead
        files = set(root.parent.glob("*.kicad_sch"))
    files |= {root.parent / name for f in files if f.exists() for name in _SIM_LIBRARY.findall(f.read_text(encoding="utf-8", errors="replace"))}
    state = (root, sorted((str(f), (st := f.stat()).st_mtime_ns, st.st_size) for f in {*files, root.with_suffix(".kicad_pro")} if f.exists()))
    if _CACHE.get(what, ("",))[0] != state:
        _CACHE.pop(what, None)
        _CACHE[what] = state, get(root)
    return _CACHE[what][1]


def exported(schematic_path: str, form: str) -> str:
    """The netlist of the whole project (a sub-sheet alone has no complete one) in one of kicad-cli's formats."""
    def get(root):
        with tempfile.TemporaryDirectory(prefix="kicad_net_") as tmp:
            out = Path(tmp) / "net.net"
            cli("sch", "export", "netlist", "--format", form, "-o", str(out), str(root))
            return out.read_text(encoding="utf-8", errors="replace")
    return _kept(form, schematic_path, get)


def _own(make, schematic_path: str):
    """make(the netlist, parsed), each caller with a copy of its own: a check that adds or edits a part must not change the
    next check's board."""
    return pickle.loads(_kept(make.__name__, schematic_path, lambda root: pickle.dumps(make(S.parse(exported(root, "kicadsexpr"))))))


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
    return _own(_as_listed, schematic_path)


def _as_listed(nl) -> tuple[list[dict], list[dict]]:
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


def _by_name(nl) -> tuple[dict, dict]:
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


def parts_and_nets(schematic_path: str) -> tuple[dict, dict]:
    """Parts {ref: {lib, value, footprint, fields, description (the symbol's), dnp, pins, pinfn}} and nets {name: [(ref, pin, type)]}."""
    return _own(_by_name, schematic_path)


# A label OUT of the root sheet is KiCad's net /OUT, and the checks call it OUT. Beside a global OUT, which is another net, it is root/OUT to them.
_ROOT = "/root"


def nets_apart(parts: dict, nets: dict) -> tuple[dict, dict]:
    """parts_and_nets' answer for what calls a net by its name without the '/' in front: no two nets have one such name."""
    for full in [n for n in nets if n.startswith("/") and n[1:] in nets]:
        there = _ROOT + full
        nets[there] = nets.pop(full)
        for ref, pin, _ in nets[there]:
            if p := parts.get(ref, {}).get("pins", {}).get(str(pin)):
                p["net"] = there[1:]
            fns = parts.get(ref, {}).get("pinfn", {})
            fns.update({fn: there for fn, n in fns.items() if n == full})
    return parts, nets


def called(net: str, nets) -> str:
    """What the checks call a net of the board or of the user's: its name without the '/' in front, by nets_apart where nets, the names they know, has two."""
    return there[1:] if net.startswith("/") and (there := _ROOT + net)[1:] in nets else net.lstrip("/")


def on_sheet(net: str) -> str:
    """The name KiCad gives a net that nets_apart renamed."""
    return net.removeprefix(_ROOT) if net.startswith(_ROOT) else net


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
