"""sch_apply: many schematic edits in one call, all-or-nothing.

The batch-of-ops design, checked after every op, follows claynicholson/copper-kicad-mcp
(sch_apply in src/copper_kicad/tools/sch_tools.py, MIT, Copyright (c) 2026 Clay Nicholson).
"""
from __future__ import annotations

import difflib
import inspect
import re
from pathlib import Path

from ..sch import sch_move, schematic as sc
from ..kicad import sexpr as S
from ..kicad.files import read_text, write_bytes
from ..answer import first
from ..app import check_not_open, mcp

_OPS = {
    # op name: (function, {op-key alias: function arg})
    "place": (sc.add_symbol, {"at": None}),
    "add_symbol": (sc.add_symbol, {}),
    "wire": (sc.connect_pins, {"from": "from_pin", "to": "to_pin"}),
    "connect_pins": (sc.connect_pins, {"from": "from_pin", "to": "to_pin"}),
    "label": (sc.label_pin, {}),
    "label_pin": (sc.label_pin, {}),
    "power": (sc.connect_power, {}),
    "connect_power": (sc.connect_power, {}),
    "power_flag": (sc.add_power_flag, {}),
    "no_connect": (sc.add_no_connect, {}),
    "delete_no_connect": (sc.delete_no_connect, {}),
    "set_field": (sc.set_symbol_field, {}),
    "move": (sch_move.move_schematic_symbol, {"at": None}),
    "delete": (sc.delete_symbol, {}),
    "add_wire": (sc.add_wire, {"points": "points_mm"}),
    "add_label": (sc.add_label, {}),
    "junction": (sc.add_junction, {}),
    "delete_junction": (sc.delete_junction, {}),
}
from ..sch import hierarchy as _hy  # noqa: E402
_OPS.update({"sheet": (_hy.add_sheet, {"at": None}), "add_sheet": (_hy.add_sheet, {}),
             "sheet_pin": (_hy.add_sheet_pin, {}), "add_sheet_pin": (_hy.add_sheet_pin, {})})

_EXAMPLES = {
    "place": '{"op":"place","lib_id":"Device:R","at":[100,50],"value":"1k","footprint":"Resistor_SMD:R_0805_2012Metric","as":"rled"}',
    "wire": '{"op":"wire","from":"$rled.2","to":"D1.1"}',
    "connect": '{"op":"connect","pin":"U1.5","net":"SDA"}  (power nets like GND/+3V3 get a power symbol)',
    "power": '{"op":"power","pin":"C1.2","power":"GND"}',
    "no_connect": '{"op":"no_connect","pin":"U1.7"}',
    "set_field": '{"op":"set_field","ref":"R1","field":"Value","value":"4k7"}',
}

_POWER_NET = re.compile(r"^(GND[A-Z]*|VCC|VDD|VSS|VEE|VBUS|[+-]\d+V\d*|[+-]\d+V|[+-]\dV\d)$")


def _connect(schematic_path, pin, net, kind="local"):
    """Pin to named net: power symbol for power nets, else a label."""
    if _POWER_NET.match(net):
        try:
            sc._resolve_symbol(f"power:{net}", Path(schematic_path).parent)
            return sc.connect_power(schematic_path=schematic_path, pin=pin, power=net)
        except Exception:
            pass
    return sc.label_pin(schematic_path=schematic_path, pin=pin, net=net, kind=kind)


def _subst(v, aliases):
    if isinstance(v, str):
        return re.sub(r"\$(\w+)", lambda m: aliases.get(m.group(1), m.group(0)), v)
    if isinstance(v, list):
        return [_subst(x, aliases) for x in v]
    return v


def _run_op(path: str, op: dict, aliases: dict):
    op = dict(op)
    name = op.pop("op", None)
    alias = op.pop("as", None)
    op = {k: _subst(v, aliases) for k, v in op.items()}
    if name == "connect":
        if "net" not in op or "pin" not in op and "pins" not in op:
            raise ValueError(f"connect needs pin(s) and net. e.g. {_EXAMPLES['connect']}")
        pins = op.get("pins") or [op["pin"]]
        res = [_connect(path, p, op["net"], op.get("kind", "local")) for p in pins]
        return res
    if name not in _OPS:
        raise ValueError(f"Unknown op {name!r}. Ops: {sorted(set(_OPS) | {'connect'})}")
    fn, keymap = _OPS[name]
    kw = {}
    for k, v in op.items():
        if k == "at":
            kw["x_mm"], kw["y_mm"] = v
        elif k in keymap and keymap[k]:
            kw[keymap[k]] = v
        else:
            kw[k] = v
    res = fn(schematic_path=path, **kw)
    if alias and isinstance(res, dict) and res.get("ref"):
        aliases[alias] = res["ref"]
    return res


def _sheets_kept(path: str):
    """A function that puts every sheet of the project back as it is now, and takes away the sheet files that came since: an edit of one sheet can
    change others (a sheet pin, a global name, the first edit of a KiCad 6 project)."""
    from ..sch.sheets import tree
    def files() -> set[Path]:
        return {n["file"] for n in tree(start=path) if n["file"].is_file()} | {Path(path).resolve()}
    was = {f: f.read_bytes() for f in files()}
    there = {f for d in {f.parent for f in was} for f in d.glob("*.kicad_sch")}

    def put_back() -> None:
        for f in {g for d in {f.parent for f in was} for g in d.glob("*.kicad_sch")} - there:
            f.unlink()
        for f, data in was.items():
            if not f.is_file() or f.read_bytes() != data:
                write_bytes(f, data)
    return put_back


@mcp.tool()
def sch_apply(schematic_path: str, ops: list[dict], dry_run: bool = False, verify: bool = True) -> dict:
    """Apply a list of schematic edits in one go. All-or-nothing: if any op fails, the file is
    restored and the error names the op and an example of the right shape.
    Ops (each a dict with "op"):
      place {lib_id, at:[x,y], value?, footprint?, rotation_deg?, mirror?, ref?, as?}
      wire {from:"R1.2", to:"D1.1"}            connect {pin|pins, net}  (GND/+5V... -> power symbol)
      power {pin, power}   power_flag {pin}    no_connect {pin}   delete_no_connect {pin}   label {pin, net, kind?}
      set_field {ref, field, value}   move {ref, at:[x,y], relative?}   delete {ref}
      add_wire {points}   add_label {text, x_mm, y_mm}   junction {x_mm, y_mm}   delete_junction {x_mm, y_mm}
      sheet {name, at?, width_mm?, height_mm?, file?}   sheet_pin {sheet, name, shape?, side?, child_pin?}
      (a sub-sheet's parts are edited with that sub-sheet's file as schematic_path)
    "as":"name" on a place op lets later ops write "$name.2" for that part's pin 2.
    dry_run applies, checks, then restores the original file. verify returns the netlist nets that
    touch the parts the batch changed, plus the ERC violation count."""
    path = str(schematic_path)
    check_not_open(path)
    put_back = _sheets_kept(path)
    aliases: dict[str, str] = {}
    results = []
    try:
        for i, op in enumerate(ops):
            try:
                results.append(_run_op(path, op, aliases))
                S.parse(read_text(path))  # file still well-formed
            except Exception as e:
                hint = _EXAMPLES.get(op.get("op", ""), "")
                raise RuntimeError(f"op #{i} {op} failed: {e}" + (f"\n  expected shape: {hint}" if hint else "")) from e
        report = {"applied": len(ops), "aliases": aliases, "results": results}
        if verify:
            from ..checks.cli_tools import run_erc
            from .sync import get_netlist
            touched = set(aliases.values())
            for r in results:
                for item in (r if isinstance(r, list) else [r]):
                    if isinstance(item, dict):
                        for key in ("ref", "pin", "from", "to"):
                            v = item.get(key)
                            if isinstance(v, str):
                                touched.add(v.split(".")[0])
            nl = get_netlist(path)
            report["nets"] = [n for n in nl["nets"] if any(p.split(".")[0] in touched for p in n["pins"])]
            erc = run_erc(path, max_items=10)
            report["erc_violations"] = erc["violations"]
            report["erc_details"] = erc["details"]
        if dry_run:
            put_back()
            report["dry_run"] = "changes discarded"
        return report
    except Exception:
        put_back()
        raise


# ============================================================================= board batch
from .. import app as _app  # noqa: E402
from ..pcb import board as _bd  # noqa: E402
from ..pcb import routing as _rt  # noqa: E402
from ..pcb import rules as _rl  # noqa: E402
from ..pcb import layout as _ly  # noqa: E402
from ..pcb import pcb_extra as _px  # noqa: E402
from ..pcb import pcb_more as _pm  # noqa: E402
from ..pcb import pcb_vias_arcs as _pv  # noqa: E402
from .._copper.pcb.board import checked_as_filled  # noqa: E402

_PCB_OPS = {f.__name__: f for f in (
    _bd.board_info, _bd.list_footprints, _bd.get_pads, _bd.move_footprint, _bd.move_footprints,
    _bd.rotate_footprint, _bd.set_footprint_side, _bd.set_footprint_locked, _bd.set_footprint_value,
    _bd.place_footprint, _bd.delete_footprint, _bd.arrange_grid, _bd.align_footprints,
    _bd.distribute_footprints, _bd.set_board_outline, _bd.add_text, _bd.add_mounting_holes,
    _rt.list_nets, _rt.assign_net, _rt.add_track, _rt.route_pads, _rt.add_via, _rt.list_tracks,
    _rt.delete_tracks, _rt.add_zone, _rt.set_copper_layers,
    _rl.list_net_classes, _rl.set_net_class, _rl.get_design_rules, _rl.set_design_rules,
    _ly.auto_place, _ly.place_near, _ly.fit_board_outline, _ly.layout_report,
    _ly.tidy_silkscreen,
    _px.add_keepout, _px.list_zones, _px.delete_zones, _px.get_net_at_point, _px.items_in_region,
    _px.via_report, _px.modify_tracks, _px.duplicate_footprint, _px.place_footprint_array,
    _px.replace_footprint, _px.group_footprints, _px.set_board_origin, _px.set_board_thickness,
    _pm.edit_pad, _pm.edit_tracks, _pm.edit_zone, _pm.edit_text, _pm.delete_items, _pm.delete_track_at, _pm.delete_graphics,
    _pm.move_footprint_text, _pv.add_via_advanced, _pv.add_arc_track)}
_PCB_ALIASES = {"move": "move_footprint", "rotate": "rotate_footprint", "place": "place_footprint",
                "delete": "delete_footprint", "route": "route_pads", "track": "add_track", "via": "add_via",
                "zone": "add_zone", "text": "add_text", "outline": "set_board_outline", "net_class": "set_net_class",
                "rules": "set_design_rules", "align": "align_footprints", "grid": "arrange_grid",
                "auto": "auto_place", "near": "place_near", "fit": "fit_board_outline",
                "keepout": "add_keepout", "array": "place_footprint_array", "duplicate": "duplicate_footprint",
                "replace": "replace_footprint", "group": "group_footprints"}
_PCB_ARGS = {"add_via": {"diameter_mm": "size_mm"}, "rotate_footprint": {"rotation_deg": "degrees"}}     # as add.via and move.footprint say it


def _pcb_op(name, op: dict):
    """(the function, its arguments) of a board op. It may be called by its alias, by the tool's own name or by the name it is listed
    under ('edit.pad', 'delete.items'), with the arguments that the tool takes. `delete` with uuids deletes items, not a footprint."""
    name = re.sub(r"^(\w+)\((\w+)=.*\)$", r"\1.\2", str(name))       # delete(items=...), as the answers write it
    fam, _, kind = name.partition(".")
    own = _app.FAMILIES.get(fam, {}) | _app.RETIRED.get(fam, {})
    name = own[kind] if kind in own else "delete_items" if name == "delete" and "uuids" in op else _PCB_ALIASES.get(name, name)
    fn = _PCB_OPS.get(name)
    if fn is None and name in _app._ALL:
        raise ValueError(f"{_app.now_names(name)} doesn't work on a board that isn't saved yet: call it by itself, before or after this batch")
    if fn is None:
        every = {*_PCB_OPS, *_PCB_ALIASES}
        close = difflib.get_close_matches(str(name), every, 4, 0.5)
        raise ValueError(f"unknown op {name!r}" + (f", near: {', '.join(close)}" if close else f". Ops: {', '.join(sorted(every))}"))
    if name == "rotate_footprint" and "rotation_deg" in op:        # everywhere else that is the angle it stands at, not a turn
        op = {"absolute": True, **op}
    op = {_PCB_ARGS.get(name, {}).get(k, k): v for k, v in op.items()}
    has = [k for k in inspect.signature(fn).parameters if k != "board_path"]
    if wrong := [k for k in op if k not in has]:
        raise ValueError(f"{name} takes no {', '.join(map(repr, wrong))}; it takes {', '.join(has)}")
    return name, fn, op


def _stands(path: str) -> dict:
    """The board file and what KiCad's check says of it: the open connections and the errors, each as (its kind, the uuids it names)."""
    from ..pcb.track_ends import _drc_json
    d = _drc_json(path)
    key = lambda v: (v["type"], *sorted(i.get("uuid", "") for i in v.get("items", ())))        # noqa: E731
    return {"file": Path(path).read_bytes(), "said": d, "open": d.get("unconnected_items", []),
            "errors": {key(v): v for v in d.get("violations", []) if v.get("severity") == "error"}}


def _judged(path: str, was: dict, short=None) -> dict:
    from ..pcb.cut_off import cut_off
    _app.forget(path)
    now = _stands(path)
    said = lambda v: {"type": v["type"], "at": [round(v["items"][0]["pos"][k], 2) for k in "xy"] if v.get("items") else None,        # noqa: E731
                      "between": [i["description"] for i in v.get("items", ())]}
    out: dict = {"open": [len(was["open"]), len(now["open"])], "errors": [len(was["errors"]), len(now["errors"])]}
    if new := [said(v) for k, v in now["errors"].items() if k not in was["errors"]]:
        out["new"] = new[:NAMED]
    if now["open"]:
        b = _app.load(path)
        loose = cut_off(b, {z.GetNetname() for z in b.Zones() if not z.GetIsRuleArea()})
        out["still_open"] = [said(v) for v in now["open"]][:NAMED]
        out |= {"cut_off_from_the_pour": loose[:NAMED]} if loose else {}
    if short or len(now["open"]) > len(was["open"]) or len(now["errors"]) > len(was["errors"]):
        Path(path).write_bytes(was["file"])
        _app.forget(path)
        out |= {"undone": True, "saved": False}
    return out


def _since(now: dict, before: dict) -> dict:
    """run_drc's answer with only the rows that KiCad's report before didn't have; its counts are still of everything."""
    from ..checks.cli_tools import brief
    had = {k: [brief(v) for v in before.get(of, ())] for k, of in
           (("details", "violations"), ("unconnected_details", "unconnected_items"), ("parity_details", "schematic_parity"))}
    return {k: first([row for row in v.whole if row not in had[k]], LISTED) if k in had else v for k, v in now.items()}


LISTED = 10             # rows of each of a DRC's lists in an answer
NAMED = 6               # errors and open connections named in an answer; the rest are counted


@mcp.tool()
def pcb_apply(board_path: str, ops: list[dict], fill: bool = False, drc: bool = False, undo_if_worse: bool = False) -> dict:
    """Apply many board edits with one load and one save. All or nothing. Each op is
    {"op": <tool name or alias>, ...that tool's arguments without board_path},
    e.g. {"op":"move","ref":"R1","x_mm":10,"y_mm":5}, {"op":"route","from_pad":"R1.2","to_pad":"D1.1"},
    {"op":"via","x_mm":20,"y_mm":8,"net":"GND"}, {"op":"zone","net":"GND","layer":"B.Cu"}.
    Aliases: move rotate place delete route track via zone text outline net_class rules align grid
    auto (auto_place) near (place_near) fit (fit_board_outline) keepout array duplicate replace group.
    The names of the list work too: "edit.pad", "edit.tracks", "delete.items" (by uuids), "delete.track_at", "add.via".
    Read tools (get_pads, list_nets, ...) work mid-batch and see earlier edits.
    fill refills zones after saving (add_zone ops imply it); drc runs run_drc at the end.
    undo_if_worse: for trying something out: pours are refilled, KiCad's check is run before and after, and the board is put back when more
    connections are open or there are more errors. Answers {open: [before, after], errors: [...], new: what wasn't there before, still_open, undone};
    drc's lists then hold only what wasn't there before either, its counts everything."""
    from ..checks.cli_tools import run_drc
    path = str(board_path)
    _app.check_not_open(path)
    was = _stands(path) if undo_if_worse else None
    k = _app._ckey(Path(path))
    board = _app.load(path)
    _app._BATCH.update(key=k, board=board, dirty=False)
    results, need_fill = [], fill
    try:
        for i, op in enumerate(ops):
            op = dict(op)
            try:
                name, fn, op = _pcb_op(op.pop("op", None), op)
            except ValueError as e:
                raise ValueError(f"op #{i}: {e}. Nothing was saved.") from None
            if name == "add_zone":
                need_fill = need_fill or op.get("fill", True)
                op["fill"] = False  # the worker fills the saved file afterwards
            try:
                results.append(fn(board_path=path, **op))
            except Exception as e:
                raise RuntimeError(f"op #{i} {name} {op} failed: {e}. Nothing was saved.") from e
        dirty = _app._BATCH["dirty"]
    except BaseException:
        _app.undo(path)
        raise
    finally:
        _app._BATCH.update(key=None, board=None, dirty=False)
    if dirty:
        _app.save(board, path)
    out = {"applied": len(ops), "saved": dirty, "results": results}
    touching = dirty and getattr(board, "touching", None)
    if touching:
        out["short"] = touching
    if need_fill or was and dirty and _app.load(path).Zones():
        out["fill"] = _rt._fill(path)
    if drc:
        out["drc"] = run_drc(path, max_items=LISTED)
        if "fill" in out:
            checked_as_filled(Path(path), Path(out["drc"]["report"]).read_text(encoding="utf-8"))
    if was:
        said = out.pop("drc", None)
        out |= _judged(path, was, touching)
        if drc:
            out["drc"] = _since(run_drc(path, max_items=LISTED) if out.get("undone") else said, was["said"])
    return out
