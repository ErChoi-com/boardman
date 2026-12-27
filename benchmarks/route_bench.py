"""Router benchmark: strip every track and via from real boards and route them again from scratch.

    python benchmarks/route_bench.py OUT_DIR [--boards name,...] [--routers builtin,freerouting]
                                             [--budget 120] [--fr-passes 100] [--fr-timeout 900]

Boards come from KiCad's own demo projects (the kicad-demos package, /usr/share/kicad/demos, or
KICAD_DEMOS) and from this repository's example. Each board is copied to OUT_DIR, every track and
via is deleted (zones stay, re-filled), and each router runs on its own copy. Every number is
measured afterwards on the board file the same way for every router:

  connections    KiCad's ratsnest before routing and after (kicad-cli DRC "unconnected_items")
  completion     share of the connections that were open before routing and are closed after
  drc            error / warning counts by type from kicad-cli DRC, footprint-library mismatch
                 warnings left out (they come from the installed libraries, not from routing)
  copper         track segments, vias, track length (mm)
  pairs          for nets named as differential pairs: skew (mm), via count each side, share coupled
  seconds        wall clock of the router call

The original hand routing of each board is measured too (router "original"), as a reference.
Writes OUT_DIR/results.json and prints a table.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEMOS = Path(os.environ.get("KICAD_DEMOS", "/usr/share/kicad/demos"))
BOARDS = {  # name: board file, small to large
    "ecc83": DEMOS / "ecc83" / "ecc83-pp.kicad_pcb",
    "stickhub": DEMOS / "stickhub" / "StickHub.kicad_pcb",
    "multichannel": DEMOS / "multichannel" / "multichannel_mixer.kicad_pcb",
    "pic_programmer": DEMOS / "pic_programmer" / "pic_programmer.kicad_pcb",
    "nodex_f407": ROOT / "examples" / "NodeX-F407" / "NodeX-F407" / "NodeX-F407.kicad_pcb",
    "openair_max": DEMOS / "openair-max" / "One-Air-Max.kicad_pcb",
    "coldfire": DEMOS / "kit-dev-coldfire-xilinx_5213" / "kit-dev-coldfire-xilinx_5213.kicad_pcb",
}
NOT_ROUTING = {"lib_footprint_issues", "lib_footprint_mismatch", "footprint_symbol_mismatch",
               "missing_footprint", "extra_footprint", "net_conflict", "duplicate_footprints",
               "silk_overlap", "silk_over_copper", "silk_edge_clearance", "text_height", "text_thickness",
               "courtyards_overlap", "malformed_courtyard", "missing_courtyard"}


def copy_project(src_pcb: Path, dst: Path) -> Path:
    """Copy a board with its project, rules and library tables (not the schematic sheets)."""
    dst.mkdir(parents=True, exist_ok=True)
    for f in src_pcb.parent.iterdir():
        if f.is_file() and f.stem == src_pcb.stem and f.suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru",
                                                                    ".kicad_prl"):
            shutil.copy2(f, dst / f.name)
        elif f.name in ("fp-lib-table", "sym-lib-table"):
            shutil.copy2(f, dst / f.name)
    return dst / src_pcb.name


def strip(pcb: Path) -> dict:
    """Delete every track, arc and via (locked ones too) and re-fill the zones."""
    import pcbnew
    b = pcbnew.LoadBoard(str(pcb))
    n = 0
    for t in list(b.GetTracks()):
        b.Delete(t)
        n += 1
    for z in list(b.Zones()):  # teardrops belong to the tracks that are gone
        if z.IsTeardropArea():
            b.Delete(z)
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    b.Save(str(pcb))
    return {"removed": n}


def drc(pcb: Path) -> dict:
    out = pcb.with_suffix(".drc.json")
    os.system(f"kicad-cli pcb drc --format json --units mm --severity-all --refill-zones "
              f"-o '{out}' '{pcb}' > /dev/null 2>&1")
    d = json.loads(out.read_text(encoding="utf-8"))
    errs, warns = Counter(), Counter()
    for v in d.get("violations", []):
        if v["type"] in NOT_ROUTING:
            continue
        (errs if v["severity"] == "error" else warns)[v["type"]] += 1
    return {"unconnected": len(d.get("unconnected_items", [])), "errors": sum(errs.values()),
            "warnings": sum(warns.values()), "error_types": dict(errs), "warning_types": dict(warns)}


def copper(pcb: Path) -> dict:
    import pcbnew
    from kicad_mcp.pcb import highspeed
    b = pcbnew.LoadBoard(str(pcb))
    segs = vias = 0
    length = 0.0
    for t in b.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T:
            vias += 1
        else:
            segs += 1
            length += t.GetLength() / 1e6
    pairs = []
    try:
        nl = highspeed.net_lengths(str(pcb))
        for p in nl.get("pairs", []):
            pairs.append({"p": p["p"], "n": p["n"], "skew_mm": p["skew_mm"],
                          "vias": [nl["nets"].get(p["p"], {}).get("vias"), nl["nets"].get(p["n"], {}).get("vias")],
                          "coupled_pct": p.get("coupled_pct")})
    except Exception as e:  # noqa: BLE001
        pairs = [{"error": str(e)[:200]}]
    return {"segments": segs, "vias": vias, "length_mm": round(length, 1), "pairs": pairs}


def run_builtin(pcb: Path, budget: int) -> dict:
    from kicad_mcp.pcb.guided_route import route_board
    r = route_board(str(pcb), ripup="none", plan={"global": {"time_budget_s": budget}})
    return {"routed": r.get("routed"), "total": r.get("total"), "failed": len(r.get("failed") or []),
            "removed_after_drc": len(r.get("removed_after_drc") or [])}


def run_freerouting(pcb: Path, passes: int, timeout: int) -> dict:
    from kicad_mcp.legacy.freerouting import route  # archived runner (PR 4); nothing else imports it
    r = route(str(pcb), passes=passes, timeout_s=timeout, keep_existing_tracks=True, runtime="java")
    return {"unrouted_reported": r.get("unrouted_reported")}


def bench(name: str, src: Path, out: Path, routers: list[str], a) -> dict:
    res = {"board": name, "source": str(src)}
    ref = copy_project(src, out / name / "original")
    res["original"] = {"drc": drc(ref), "copper": copper(ref)}
    for router in routers:
        pcb = copy_project(src, out / name / router)
        strip(pcb)
        before = drc(pcb)
        t = time.time()
        try:
            info = run_builtin(pcb, a.budget) if router == "builtin" else run_freerouting(pcb, a.fr_passes,
                                                                                            a.fr_timeout)
        except Exception as e:  # noqa: BLE001
            info = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
        secs = round(time.time() - t, 1)
        after = drc(pcb)
        opened = before["unconnected"]
        closed = max(0, opened - after["unconnected"])
        res[router] = {"seconds": secs, "open_before": opened, "drc": after, "copper": copper(pcb),
                       "completion_pct": round(100.0 * closed / opened, 1) if opened else 100.0, "info": info}
        print(f"  {name:15s} {router:12s} {res[router]['completion_pct']:6.1f}% "
              f"open {after['unconnected']:4d}/{opened:<4d} err {after['errors']:3d} warn {after['warnings']:3d} "
              f"vias {res[router]['copper']['vias']:4d} len {res[router]['copper']['length_mm']:8.1f} "
              f"{secs:6.0f}s", flush=True)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--boards", default=",".join(BOARDS))
    ap.add_argument("--routers", default="builtin,freerouting")
    ap.add_argument("--budget", type=int, default=120, help="built-in router time_budget_s")
    ap.add_argument("--fr-passes", type=int, default=100)
    ap.add_argument("--fr-timeout", type=int, default=900)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    rfile = out / "results.json"
    if rfile.exists():
        results = json.loads(rfile.read_text())
    for name in a.boards.split(","):
        if not BOARDS[name].exists():
            print(f"  {name}: {BOARDS[name]} not found, skipped")
            continue
        results[name] = bench(name, BOARDS[name], out, a.routers.split(","), a)
        rfile.write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
