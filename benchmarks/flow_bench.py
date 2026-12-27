"""Whole-board benchmark: a netlist to a routed board with boardman's own tools, scored the same way every time.

    python benchmarks/flow_bench.py OUT_DIR [--boards blinker,buck,sense,rover] [--steps place,zone,route,silk]
                                            [--reuse OTHER_OUT] [--sizes rover=70x50]

Each board starts from its netlist (benchmarks/boards/*.net, and the SenseNode of the tests), gets the outline in
SIZES and goes through the steps. --reuse takes the synced, unplaced project of an earlier run, so only the steps are
timed; the boards run side by side in their own processes. --steps finish is finish_board in place of the single steps. What is measured, on the saved board file:

  open, err      connections left open and DRC errors, zones refilled (kicad-cli)
  signal         track length of the nets with no pour (mm), and x the shortest tree over their pads (Euclidean
                 minimum spanning tree: a lower bound no router reaches, since tracks turn by 45 degrees)
  gnd_tracks     track length of the poured nets (mm): on a board with a ground layer it should be short stubs
  gnd_far        pads of poured nets, on a layer their pour is not on, whose copper path to the pour is over 2 mm;
                 of all such pads
  gnd_worst      the longest of those paths (mm)
  vias           signal vias + vias of poured nets
  narrow         nets with a load in the intent whose thinnest needed track is over IPC-2221's 10 C rise
                 (check_copper's track and via current failures)
  decap          the longest path from a decoupling capacitor to its supply pin, straight line (mm)
  seconds        per step
Writes OUT_DIR/results.json and prints a table.
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
NETS = {n: ROOT / "benchmarks" / "boards" / f"{n}.net" for n in ("blinker", "buck", "rover")}
NETS["sense"] = ROOT / "tests" / "testdata" / "e2e_board" / "board.net"
SIZES = {"blinker": (40, 30), "buck": (60, 40), "sense": (40, 30), "rover": (60, 45)}


def _mst(pts) -> float:
    """Length of the shortest tree over points [(x, y)] (Prim)."""
    if len(pts) < 2:
        return 0.0
    best = [math.dist(pts[0], p) for p in pts]
    left, total = set(range(1, len(pts))), 0.0
    while left:
        i = min(left, key=best.__getitem__)
        total += best[i]
        left.remove(i)
        for j in left:
            best[j] = min(best[j], math.dist(pts[i], pts[j]))
    return total


def _pour_paths(b, name: str) -> dict:
    """{pad: mm of copper from the pad to the nearest place where its net's fill is joined} for the pads of a
    poured net whose own layers hold none of the fill."""
    import pcbnew
    fills = {}
    for z in b.Zones():
        if z.GetNetname() == name and not z.GetIsRuleArea():
            for lid in z.GetLayerSet().Seq():
                fills.setdefault(lid, []).append(z.GetFilledPolysList(lid))
    pads = [p for f in b.GetFootprints() for p in f.Pads() if p.GetNetname() == name and p.IsOnCopperLayer()]
    tracks = [t for t in b.GetTracks() if t.GetNetname() == name]

    def in_fill(lid, pos, r=0):
        return any(s.Collide(pos, r) for s in fills.get(lid, []))
    nodes, joined = defaultdict(list), set()

    def key(lid, pos):
        return lid, round(pos.x / 1000), round(pos.y / 1000)

    def link(a, c, w):
        nodes[a].append((c, w))
        nodes[c].append((a, w))
    for t in tracks:
        if t.Type() == pcbnew.PCB_VIA_T:
            ls = [x for x in b.GetEnabledLayers().CuStack() if t.IsOnLayer(x)]
            for x in ls:
                link(("via", t.m_Uuid.AsString()), key(x, t.GetPosition()), 0.0)
                if in_fill(x, t.GetPosition(), int(t.GetWidth(x) / 2)):
                    joined.add(("via", t.m_Uuid.AsString()))
        else:
            a, c = key(t.GetLayer(), t.GetStart()), key(t.GetLayer(), t.GetEnd())
            link(a, c, t.GetLength() / 1e6)
            if in_fill(t.GetLayer(), t.GetStart()) or in_fill(t.GetLayer(), t.GetEnd()):
                joined |= {a}
    ends = [(k, pcbnew.VECTOR2I(k[1] * 1000, k[2] * 1000)) for k in list(nodes) if k[0] != "via"]
    segs = [(t.GetLayer(), pcbnew.SEG(t.GetStart(), t.GetEnd()), key(t.GetLayer(), t.GetStart()),
             key(t.GetLayer(), t.GetEnd())) for t in tracks if t.Type() != pcbnew.PCB_VIA_T]
    for k, pos in ends:                         # a tee onto the middle of a track
        for lid, s, a, c in segs:
            if k[0] == lid and k not in (a, c) and s.Distance(pos) <= 2000:
                link(k, a, math.dist(k[1:], a[1:]) / 1000)
                link(k, c, math.dist(k[1:], c[1:]) / 1000)
    far = {}
    for i, p in enumerate(pads):
        n = ("pad", i)
        on = [x for x in b.GetEnabledLayers().CuStack() if p.IsOnLayer(x)]
        if any(x in fills and in_fill(x, p.GetPosition(), int(max(p.GetSize().x, p.GetSize().y) / 2) + 300000)
               for x in on):
            joined.add(n)
        else:
            far[n] = f"{p.GetParentFootprint().GetReference()}.{p.GetNumber()}"
        for k, pos in ends:
            if k[0] in on and p.HitTest(pos):
                link(n, k, 0.0)
        for t in tracks:                        # a via standing in the pad
            if t.Type() == pcbnew.PCB_VIA_T and p.HitTest(t.GetPosition()):
                link(n, ("via", t.m_Uuid.AsString()), 0.0)
    out = {}
    for n, ref in far.items():
        dist, q = {n: 0.0}, [(0.0, 0, n)]
        out[ref] = None
        c = 0
        while q:
            d, _, u = heapq.heappop(q)
            if d > dist[u]:
                continue
            if u in joined:
                out[ref] = round(d, 2)
                break
            for v, w in nodes[u]:
                if d + w < dist.get(v, 1e9):
                    dist[v] = d + w
                    c += 1
                    heapq.heappush(q, (d + w, c, v))
    return out


def measure(pcb: Path) -> dict:
    import pcbnew
    from kicad_mcp.checks.copper_check import check_copper
    rep = pcb.with_suffix(".bench.json")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--units", "mm", "--severity-all", "--refill-zones",
                    "--save-board", "-o", str(rep), str(pcb)], capture_output=True, stdin=subprocess.DEVNULL)
    drc = json.loads(rep.read_text(encoding="utf-8"))
    b = pcbnew.LoadBoard(str(pcb))
    poured = {z.GetNetname() for z in b.Zones() if not z.GetIsRuleArea() and not z.IsTeardropArea()}
    sig = gnd = 0.0
    vias = [0, 0]
    for t in b.GetTracks():
        on_pour = t.GetNetname() in poured
        if t.Type() == pcbnew.PCB_VIA_T:
            vias[on_pour] += 1
        elif on_pour:
            gnd += t.GetLength() / 1e6
        else:
            sig += t.GetLength() / 1e6
    pts = defaultdict(list)
    for f in b.GetFootprints():
        for p in f.Pads():
            if p.GetNetname() and p.GetNetname() not in poured:
                pts[p.GetNetname()].append((p.GetPosition().x / 1e6, p.GetPosition().y / 1e6))
    low = sum(_mst(v) for v in pts.values())
    paths = {k: v for n in poured for k, v in _pour_paths(b, n).items()}
    known = [v for v in paths.values() if v is not None]
    sch = pcb.with_suffix(".kicad_sch")
    narrow = sorted({x["net"] for x in check_copper(str(sch)).get("findings", [])
                     if x["check"] in ("track_current", "via_current") and x.get("ok") is False})
    types = defaultdict(int)
    for v in drc.get("violations", []):
        types[f"{v['severity']}:{v['type']}"] += 1
    bb = b.GetBoardEdgesBoundingBox()
    return {"open": len(drc.get("unconnected_items", [])),
            "err": sum(n for t, n in types.items() if t.startswith("error")), "drc": dict(types),
            "signal_mm": round(sig, 1), "signal_x": round(sig / low, 2) if low else None, "lower_mm": round(low, 1),
            "gnd_tracks_mm": round(gnd, 1), "gnd_pads": len(paths),
            "gnd_far": sum(1 for v in paths.values() if v is None or v > 2), "gnd_worst_mm": max(known, default=0.0),
            "vias": vias, "narrow": narrow, "area_mm2": round(bb.GetWidth() * bb.GetHeight() / 1e12)}


def run(name: str, out: Path, steps: list[str], reuse: Path | None, size) -> dict:
    from kicad_mcp.pcb import board, guided_route, layout, routing, rules
    from kicad_mcp.explore import finish
    from kicad_mcp.design.netlist_design import design_from_netlist
    d, secs = out / name, {}
    pcb = d / f"{name}.kicad_pcb"
    shutil.rmtree(d, ignore_errors=True)
    if reuse and (reuse / name).exists():
        shutil.copytree(reuse / name, d)
    else:
        t = time.time()
        design_from_netlist(str(d), name, NETS[name].read_text(encoding="utf-8"))
        rules.set_design_rules(str(pcb), preset="jlcpcb")
        secs["netlist"] = round(time.time() - t, 1)
        shutil.copytree(d, out / "start" / name, dirs_exist_ok=True)
    board.set_board_outline(str(pcb), 100, 100, *size)
    todo = {"place": lambda: layout.auto_place(str(pcb), seed=1),
            "zone": lambda: routing.add_zone(str(pcb), "GND", layer="B.Cu", fill=False),
            "zones": lambda: [routing.add_zone(str(pcb), "GND", layer=x, fill=False) for x in ("F.Cu", "B.Cu")],
            "route": lambda: guided_route.route_board(str(pcb)),
            "silk": lambda: layout.tidy_silkscreen(str(pcb)),
            "finish": lambda: finish.finish_board(str(pcb))}
    res = {"board": name}
    for s in steps:
        t = time.time()
        r = todo[s]()
        secs[s] = round(time.time() - t, 1)
        if s == "place":
            rep = r.get("principles_report") or {}
            res["decap_worst_mm"] = rep.get("decap_worst_mm")
            res["limits_broken"] = len(rep.get("limits_broken") or [])
            res["ratsnest_mm"] = r.get("ratsnest_after_mm")
            shutil.copytree(d, out / "placed" / name, dirs_exist_ok=True)
    return {**res, **measure(pcb), "seconds": secs}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out")
    ap.add_argument("--boards", default=",".join(SIZES))
    ap.add_argument("--steps", default="place,zone,route,silk")
    ap.add_argument("--reuse", help="folder of unplaced (OUT/start) or placed (OUT/placed) projects of an earlier run")
    ap.add_argument("--sizes", default="", help="name=WxH,...")
    ap.add_argument("--one", help=argparse.SUPPRESS)
    a = ap.parse_args()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    sizes = dict(SIZES, **{k: tuple(map(float, v.split("x"))) for k, v in
                           (s.split("=") for s in a.sizes.split(",") if s)})
    if a.one:
        r = run(a.one, out, a.steps.split(","), Path(a.reuse).resolve() if a.reuse else None, sizes[a.one])
        (out / f"{a.one}.json").write_text(json.dumps(r, indent=1), encoding="utf-8")
        return

    def one(n):
        p = subprocess.run([sys.executable, __file__, *sys.argv[1:], "--one", n], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
        if p.returncode:
            return {"board": n, "error": p.stderr[-1500:]}
        return json.loads((out / f"{n}.json").read_text(encoding="utf-8"))
    with ThreadPoolExecutor(1 if "finish" in a.steps else 4) as ex:     # finish_board uses the whole machine itself
        rows = list(ex.map(one, a.boards.split(",")))
    (out / "results.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(f"{'board':9}{'open':>5}{'err':>4}{'signal':>8}{'x low':>6}{'gnd trk':>8}{'gnd far':>8}{'worst':>6}"
          f"{'vias':>8}  {'seconds':9} narrow")
    for r in rows:
        if "error" in r:
            print(f"{r['board']:9} {r['error']}")
            continue
        print(f"{r['board']:9}{r['open']:5}{r['err']:4}{r['signal_mm']:8}{r['signal_x']:6}{r['gnd_tracks_mm']:8}"
              f"{r['gnd_far']:4}/{r['gnd_pads']:<3}{r['gnd_worst_mm']:6}{r['vias'][0]:4}+{r['vias'][1]:<3}"
              f"  {sum(r['seconds'].values()):<9.0f} {' '.join(r['narrow'])}")


if __name__ == "__main__":
    main()
