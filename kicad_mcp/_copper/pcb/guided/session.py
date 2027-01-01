"""One routing of a board file as one transaction: read it (boardfile.py), route it (v2/engine.py), write what KiCad accepts.

    analyze(pr)                         -> facts for a model to write a plan (read-only)
    route(pr, plan, ripup=..., ...)     -> routes, verifies with KiCad DRC, repairs or removes
                                           anything KiCad rejects, restores the board on failure

"""
from __future__ import annotations

import copy
import shutil
import time

from ... import project as projmod
from ...mcp.registry import ToolError
from .. import board as boardmod, boardfile as F
from . import model, plan as planmod
from ..core.types import WORK_PER_SECOND, Budget
from ..v2.kept import stubs


def load_board(pr, ripup: str = "none", nets: list[str] | None = None, with_before: bool = False):
    """-> (model.Board, extract dict, before-stats | None, ripped count). Nothing is saved."""
    F.need_board(pr)
    ops = []
    if with_before:
        ops.append({"op": "stats"})
    ops.append({"op": "ripup", "mode": ripup, "nets": nets or []})
    ops.append({"op": "extract"})
    res = F.run(pr.pcb, ops, save=False)
    ex = res[-1]
    b = model.Board(ex, model.dru_minimums(pr.dir / f"{pr.name}.kicad_dru"))
    if not b.pads:
        raise ToolError("the board has no footprints yet", code="EMPTY_BOARD",
                        fix="pcb_sync() to pull the parts from the schematic, then pcb_place(auto=true)")
    return b, ex, (res[0] if with_before else None), res[-2]["removed"]


def _select(cfg, board, nets, own=True):
    """Restrict routing to the named nets (names / globs). Returns the selected set or None. own: the caller chose them one by
    one, so what is left out by itself (a ground net with no pour) is routed too."""
    if not nets:
        return None
    names = planmod._Names(board)
    sel = set()
    for pat in nets:
        sel.update(names.match(pat, "argument nets"))
    for n, nc in cfg.nets.items():
        if n not in sel:
            nc.skip, nc.skip_reason = True, "not selected"
        elif own and nc.skip and not nc.explicit:
            nc.skip, nc.skip_reason = False, None      # naming a net explicitly beats the default "leave it for the pour"
    return sel


def route(pr, plan: dict | None = None, *, ripup: str = "none", nets: list[str] | None = None,
          dry_run: bool = False, while_open: str = "refuse", progress=None,
          pour_rescue: bool = True, still: list[str] | None = None) -> dict:
    """Route the board with the guided router. See tools/route_tools.py for the user-facing contract.
    pour_rescue: a pad left to its pour that the run's own tracks closed in is routed again (see _rescue_pour_pads).
    ripup='move': the copper of nets may move; still: nets to route as well, whose copper stays where it is."""
    t0 = time.time()
    F.need_board(pr)
    if ripup == "nets" and not nets:
        raise ToolError("ripup='nets' needs nets=[...] (which nets to rip up and re-route)", code="BAD_ARGUMENT",
                        fix="pass nets=['/USB_DP','/USB_DN'] — or ripup='all' to re-route everything")
    if nets is not None and (not isinstance(nets, (list, tuple)) or not all(isinstance(n, str) for n in nets)):
        raise ToolError("nets must be a list of net names / globs", code="BAD_ARGUMENT", fix="e.g. nets=['/USB_D?','VBUS']")
    if nets and ripup == "all":
        raise ToolError("ripup='all' with nets=[...] would delete every track on the board but only re-route "
                        f"{len(nets)} net pattern(s)", code="BAD_ARGUMENT",
                        fix="use ripup='nets' to re-route just those nets, or drop nets to re-route the whole board")
    if not dry_run:
        projmod.guard_writable(pr.pcb, while_open)

    def prog(f, msg):
        if progress:
            try:
                progress(f, msg)
            except Exception:  # noqa: BLE001
                pass
    dru = model.dru_minimums(pr.dir / f"{pr.name}.kicad_dru")
    prog(0.02, "reading the board")
    b, ex, before, _ = load_board(pr, "none", with_before=True)
    cfg = planmod.resolve(b, plan)              # validates the plan before anything is touched
    own = ripup != "move"                       # there the names say what may move
    sel = _select(cfg, b, nets, own)
    rip_nets = sorted(sel) if (ripup == "nets" and sel) else []
    ripped, kept = 0, None
    if ripup == "move":                         # what these nets have leaves the board and comes back as copper the search may move
        rip = {n for n, nc in cfg.nets.items() if not nc.skip and n in b.nets and not b.nets[n].has_pour}
        nets = [*nets, *still] if nets and still else nets
        ripup, rip_nets = "nets", sorted(rip)
        kept = {"tracks": [t for t in ex["tracks"] if t[0] in rip and not t[8]], "vias": [v for v in ex["vias"] if v[0] in rip and not v[8]]}
        poured = {n for n, nc in cfg.nets.items() if not nc.skip and n in b.nets and b.nets[n].has_pour}
        kept["stubs"] = stubs(b, ex, poured)
        rip_nets += [row for s in kept["stubs"] for row in (*s["tracks"], s["via"])]
    if ripup != "none":
        b, ex, _, ripped = load_board(pr, ripup, rip_nets)
        cfg = planmod.resolve(b, plan)
        sel = _select(cfg, b, nets, own)
    cfg.x.kept = kept
    warnings = list(b.warnings) + list(cfg.warnings)

    # the search and KiCad's verdict run on a scratch copy; the write stays here
    out = _laid(pr, cfg, ex, before, ripup=ripup, rip_nets=rip_nets, ripped=ripped, dry_run=dry_run, warnings=warnings, prog=prog, t0=t0, dru=dru)
    if pour_rescue and not dry_run:
        out = _rescue_pour_pads(pr, plan, out, ripup=ripup, sel=sel, progress=progress, while_open=while_open)
    return out


RESCUE_BUDGET_S = 120


def _rescue_pour_pads(pr, plan, out: dict, *, ripup: str, sel, progress=None, while_open: str = "refuse") -> dict:
    """A pad left to its pour (GND, a supply) is joined in the pours pass, after the signals: by then the signal
    tracks laid round it may close it in, and the bridge search only ever looks for a way through them. Here the
    pour net and the nets that close the pad in are ripped up and routed again together, the pad's net named
    (so it is routed, not left to the pour). Only nets this run was allowed to rip up (ripup 'all', or 'nets'
    naming them all): copper the caller asked to keep stays. The second run is kept only when the board ends with
    fewer open connections and no more DRC errors; otherwise, or if it fails, the file is put back byte for byte."""
    known = getattr(out.get("_cfg"), "nets", None) or {}
    cut = [e for e in out.get("failed") or [] if e.get("to") == "pour" and e.get("blocked_by")]
    nets = sorted({e["net"] for e in cut} | {n for e in cut for n in e["blocked_by"] if n in known})
    if not cut or ripup == "none" or Budget.late() or not set(nets) - {e["net"] for e in cut}:
        return out
    if ripup == "nets" and not set(nets) <= set(sel or ()):
        return out
    open0, err0 = out.get("unrouted_after"), (out.get("drc") or {}).get("errors")
    if open0 is None:
        return out
    original = pr.pcb.read_bytes()
    p2 = copy.deepcopy(plan) if plan else {}
    g = p2.setdefault("global", {})
    g["time_budget_s"] = min(float(g.get("time_budget_s", 90)), RESCUE_BUDGET_S)
    prog = (lambda f, m: progress(0.97 + 0.03 * f, m)) if progress else None
    out["pour_rescue"] = {"nets": nets, "kept": False}
    r2 = None
    try:
        r2 = route(pr, p2, ripup="nets", nets=nets, progress=prog, while_open=while_open, pour_rescue=False)
    except Exception as e:  # noqa: BLE001 — a failed second try never costs the first run's result
        out["pour_rescue"]["why"] = str(e)
        r2 = None
    finally:
        d2 = (r2 or {}).get("drc") or {}
        open2 = (r2 or {}).get("unrouted_after")
        keep = (r2 is not None and r2.get("written") and open2 is not None and open2 < open0
                and ((d2.get("errors") or 0) <= err0 if err0 is not None else not d2.get("new_errors")))
        if not keep and pr.pcb.read_bytes() != original:
            tmp = pr.pcb.with_name(pr.pcb.name + ".copper-tmp")
            tmp.write_bytes(original)
            tmp.replace(pr.pcb)     # all-or-nothing, as the write in _laid
    if not keep:
        return out
    out["failed"] = [e for e in out.get("failed") or [] if e.get("net") not in nets] + list(r2.get("failed") or [])
    total = int(out.get("total") or 0)
    out["routed"] = min(total, int(out.get("routed") or 0) + (open0 - open2))
    out["percent"] = round(100.0 * out["routed"] / total, 1) if total else 100.0
    out["unrouted_after"], out["written"] = open2, True
    a1, a2 = out.get("added") or {}, r2.get("added") or {}
    out["added"] = {k: round((a1.get(k) or 0) + (a2.get(k) or 0), 3) for k in set(a1) | set(a2)}
    out["seconds"] = round((out.get("seconds") or 0) + (r2.get("seconds") or 0), 1)
    for k in ("drc", "totals", "revision", "constraints", "diff_pairs", "_board"):
        if k in r2:
            out[k] = r2[k]
    out.setdefault("nets", {}).update(r2.get("nets") or {})
    for k in ("checkpoint", "previous"):
        out[k] = out.get(k) or r2.get(k)
    out.pop("not_written", None)
    out["pour_rescue"] = {"nets": nets, "kept": True, "closed": open0 - open2}
    return out


def _laid(pr, cfg, ex, before, *, ripup, rip_nets, ripped, dry_run, warnings, prog, t0, dru):
    """The search and the KiCad judge run in ``pcb/v2/engine.py`` on a scratch copy
    of the project; this function owns the write. The board file is replaced once, by the scratch board KiCad
    judged, after a checkpoint — or not at all: dry_run, plan-only stages, and every run that closed no
    connection (whatever copper it laid on the scratch copy: supply stubs, a rip-up). The file is then
    byte-identical to what it was."""
    from ..v2 import engine as v2engine
    scratch = F.scratch(pr)
    keep_scratch = False
    try:
        if ripup != "none":
            F.run(scratch.pcb, [{"op": "ripup", "mode": ripup, "nets": rip_nets}, {"op": "fill"}], save=True)
        prog(0.04, "KiCad DRC of the board before routing (new errors are counted against it)")
        baseline_raw = F.violations(scratch)
        out = v2engine.route(pr, cfg, cfg.x, ex, scratch=scratch, baseline_raw=baseline_raw,
                             budget_units=int(cfg.time_budget * WORK_PER_SECOND), progress=prog)
        judged = bool(out.pop("_judged", False))
        targets = out.pop("_targets", None) or {n for n, nc in cfg.nets.items() if not nc.skip}
        touched = out.pop("_touched", None) or []
        for k in ("_unconnected", "_stats", "_commit", "_ctx", "_scratch"):
            out.pop(k, None)
        add = out["added"]
        new_copper = bool(add["tracks"] or add["vias"])
        removed = out.get("removed_after_drc") or []
        cp, reverted, written = None, False, False
        # a run that closed no connection (KiCad's ratsnest of the judged scratch board) writes nothing: copper that
        # connects nothing (reserved vias) is no result, and a rip-up that bought nothing is undone
        closed = int(out.get("routed") or 0) > 0 and new_copper
        discarded = judged and not dry_run and not closed and (new_copper or bool(ripped))
        # ... and so is a rip-up the engine had nothing to commit for (every connection failed in the search: the
        # judge never ran) — the rip-up only ever happened on the scratch copy, and the report must say so
        unjudged_rip = (not judged) and not dry_run and bool(ripped)
        if unjudged_rip and not new_copper:
            reverted = True
        if judged and not dry_run:
            if discarded:
                reverted = True             # leave the board exactly as it was
                new_copper = False
                out["added"] = {"tracks": 0, "vias": 0, "length_mm": 0}
            elif new_copper:
                prog(0.96, "writing the routed board")
                cp = projmod.checkpoint(pr, "before-guided-route")
                tmp = pr.pcb.with_name(pr.pcb.name + ".copper-tmp")
                try:
                    shutil.copy2(scratch.pcb, tmp)
                    tmp.replace(pr.pcb)     # all-or-nothing: one atomic replace by the board KiCad judged
                finally:
                    tmp.unlink(missing_ok=True)
                written = True
        target = scratch if (judged and dry_run) else pr
        st, exf = F.run(target.pcb, [{"op": "stats"}, {"op": "extract"}], save=False)
        drc = None
        if judged and not reverted:
            prog(0.97, "final KiCad DRC")
            drc = boardmod.drc(target, parity=False)
            drc.update({k: v for k, v in (out.get("drc") or {}).items()
                        if k in ("new_errors", "new_top", "constraint_errors")})
            if not drc.get("new_top"):
                drc.pop("new_top", None)
        total = sum(v for n, v in (ex.get("unconnected_by_net") or {}).items() if n in targets)
        if judged:
            left = total if reverted else sum(v for n, v in st["unconnected_by_net"].items() if n in targets)
        else:
            left = total - out["routed"] if dry_run else total      # plan-only: proposed (dry run) / nothing written
        left = max(0, min(total, left))
        fb = model.Board(exf, dru)
        out.update({
            "routed": total - left, "total": total,
            "percent": round(100.0 * (total - left) / total, 1) if total else 100.0,
            "unrouted_before": before["unconnected"], "unrouted_after": st["unconnected"],
            "nets": {n: st["net_stats"][n][:2] for n in touched if n in st["net_stats"]} if judged else {},
            "ripped_up": ripped, "totals": st["totals"], "drc": drc,
            "warnings": list(warnings) + [w for w in out.get("warnings") or [] if w not in warnings],
            "seconds": round(time.time() - t0, 1), "written": written, "checkpoint": cp,
            "revision": projmod.revision(pr.pcb), "_board": fb, "_cfg": cfg,
        })
        if drc is None:
            out.pop("drc", None)
        if reverted:
            # nothing of this run is on the board: the constraints block of its (discarded) copper goes, and the
            # one of the board AS IT IS takes its place — measured on the file, with no KiCad verdict claimed
            _constraints_as_is(out, cfg, fb, st)
        pairs = _pair_report(cfg, st["net_stats"], {r["net"] for r in removed}, out.get("constraints"))
        if pairs and judged:
            out["diff_pairs"] = pairs
        if not total and not new_copper:
            out["nothing_to_route"] = True
        if reverted:
            out["ripped_up"] = 0
            if ripped:
                out["not_written"] = ("no connection could be routed with this plan, so the rip-up was undone: the "
                                      "board is unchanged (see failed / findings)")
            elif not total:
                # nothing was open: the copper proposed on top (a reserved via) connects nothing
                out["not_written"] = ("every connection the plan selects is already made, and the copper proposed "
                                      "on top of it connects nothing: nothing was written, the board is unchanged")
            else:
                out["not_written"] = ("no connection could be routed with this plan: nothing was written, the board "
                                      "is unchanged (see failed / findings)")
            for k in ("removed_after_drc", "repairs"):
                out.pop(k, None)            # they describe copper that was not kept (constraints: see above)
        elif not judged and not dry_run and out.get("not_committed") and (new_copper or total):
            out["not_written"] = out["not_committed"]
            if ripped:                      # plan-only stages after a rip-up: proposed copper, nothing written
                out["ripped_up"] = 0
                out["not_written"] += " — the rip-up was undone: the board is unchanged"
        if ripped and written:
            out["previous"] = {"unrouted": before["unconnected"], **before["totals"],
                               "restore": f"checkpoint(action='restore', id='{cp}')"}
        if dry_run:
            out["dry_run"] = True
            if judged:
                out["_scratch"] = scratch
                keep_scratch = True         # the caller renders from it, then deletes it
        return out
    finally:
        if not keep_scratch:
            shutil.rmtree(scratch.dir, ignore_errors=True)


def _constraints_as_is(out: dict, cfg, board, stats: dict) -> None:
    """out['constraints'] of a run that kept none of its copper: the block of the unchanged board (existing copper
    only, KiCad's open connections of that file), or no block when the board has no constraints. A failure to
    measure is a warning, never the loss of the routing result."""
    out.pop("constraints", None)
    x = getattr(cfg, "x", None)
    cons = getattr(x, "cons", None)
    if cons is None or not cons.any():
        return
    try:
        from ..v2 import constraints as cmod
        rep = cmod.measure_board(board, x, (stats or {}).get("unconnected_by_net"))
    except Exception as e:  # noqa: BLE001
        out.setdefault("warnings", []).append(f"electrical constraints could not be measured ({type(e).__name__}: {e})")
        return
    if rep:
        out["constraints"] = rep


def _pair_report(cfg, net_stats, removed, cons=None):
    """out['diff_pairs']. ``cons``: the v2 engine's ``constraints`` block of the same result — a pair it reports
    as coupled lanes is described as that here, with the same lengths (KiCad's figure: via height included, the
    stretch inside a pad not), so the two parts of one result never contradict each other."""
    rows = {(r.get("p"), r.get("n")): r for r in (cons or {}).get("pairs") or [] if isinstance(r, dict)}
    out = []
    for n, nc in cfg.nets.items():
        if nc.dp_role != "p" or nc.skip:
            continue
        m = nc.dp_partner
        if n in removed or m in removed or n not in net_stats or m not in net_stats:
            continue
        lp, ln = net_stats[n][0], net_stats[m][0]
        coupling = "sequential: N routed right after P along P's path, spacing = clearance (not gap-controlled)"
        skew = round(abs(lp - ln), 2)
        row = rows.get((n, m))
        if row is not None and isinstance(row.get("len"), list) and len(row["len"]) == 2 and None not in row["len"]:
            lp, ln = round(row["len"][0], 2), round(row["len"][1], 2)
            skew = round(float(row.get("skew", abs(row["len"][0] - row["len"][1]))), 2)
            if row.get("lanes") is True:
                coupling = (f"coupled lanes: {row.get('coupled')} % of the pair runs side by side at "
                            f"{row.get('gap_seen', row.get('gap'))} mm (figures: constraints.pairs)")
        out.append({"p": n, "n": m, "coupling": coupling, "len_p": lp, "len_n": ln, "skew_mm": skew})
    return out


def analyze(pr, *, ripup: str = "none", nets: list[str] | None = None, heatmap_path=None, limit: int = 100) -> dict:
    """Everything a model needs to write a routing plan — read-only."""
    from . import analysis as an
    b, ex, _before, ripped = load_board(pr, ripup)
    cfg = planmod.resolve(b, None)
    facts = planmod.classify(b)
    if nets:
        names = planmod._Names(b)
        keep = set()
        for pat in nets:
            keep.update(names.match(pat, "argument nets"))
        facts_view = {n: f for n, f in facts.items() if n in keep}
    else:
        facts_view = facts
    rows, more = an.net_table(b, facts_view, limit)
    cong = an.congestion(b, cfg)
    x0, y0, x1, y1 = b.bbox
    R = b.rules
    classes = {}
    for net in b.nets.values():
        if len(net.pads) >= 2:
            classes.setdefault(net.cls, [net.width, net.clearance, net.via, net.drill])
    out = {
        "board": {"size_mm": [round(x1 - x0, 2), round(y1 - y0, 2)], "origin": [round(x0, 2), round(y0, 2)],
                  "extent": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                  "outline_closed": b.outline_closed, "layers": an.layer_stack(b)},
        "rules": {"min_clearance": R["clearance"], "min_track": R["track_width"], "min_via": [R["via"], R["drill"]],
                  "edge_clearance": R["edge_clearance"], "hole_clearance": R["hole_clearance"],
                  "hole_to_hole": R["hole_to_hole"]},
        "net_classes": {"columns": ["track", "clearance", "via", "drill"], **classes},
        "routing": {"unrouted_connections": ex.get("unconnected"), **ex.get("totals", {}),
                    "nets_to_route": sum(1 for f in facts.values() if f["unrouted"])},
        "nets": {"columns": ["net", "kind", "pads", "unrouted", "est_mm", "class", "track", "clearance", "flags"],
                 "rows": rows},
        "pours": b.pours, "keepouts": b.keepouts,
        "congestion": {k: v for k, v in cong.items() if not k.startswith("_")},
        "suggested_plan": planmod.default_plan(b, facts),
        "plan_schema": planmod.SCHEMA_TEXT,
    }
    if more:
        out["nets"]["more"] = f"{more} more nets not listed — pass nets=['<glob>'] to see them"
    if ripup != "none":
        out["routing"]["as_if_ripped_up"] = ripped
    else:
        quality = an.copper_quality(b)
        if quality:
            out["routing"]["quality"] = quality
    if b.warnings:
        out["warnings"] = b.warnings
    if heatmap_path:
        out["_heatmap"] = an.heatmap(b, cong, str(heatmap_path))
    return out
