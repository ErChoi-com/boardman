"""Does everything fit?    python check_case.py BOARD.json [STICK.step]      (needs cadquery; BOARD.json comes from make_board.py finish)

Every part of the board stands as a box of its own height, the stick as its real shape when there is a model of it. The levers and caps are
tried at rest and fully pressed. Prints each pair that shares space, and ends with 1 if there is one."""
import itertools
import json
import os
import sys

import cadquery as cq

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_case as m  # noqa: E402

TALL = (("USB_C", 3.26), ("JST_PH", 5.6), ("E73", 2.3), ("SKRB", 0.55), ("TS-1088", 2.0), ("FPC", 1.1), ("SOT-23", 1.25), ("D_SOD-123F", 1.1), ("SOD-323", 1.1), ("LGA", 0.9), ("QFN", 1.0),
        ("LED", 0.7), ("C_0603", 0.95), ("_0402", 0.6), ("SolderWire", 1.5))
# what touches on purpose: caps rest on switches, pins sit in holes, the trigger on its pin
TOUCH = 0.02                                       # mm3


def main(board, stick=None):
    things = {"board": m.plate(-2.2, 2.0, m.BOARD)}
    for x, y in m.SCREWS:
        things["board"] = things["board"].cut(m.rod(x, y, 2.2, 0, 9))
    for *_, x, y in m.ears():
        things["board"] = things["board"].cut(m.rod(x, y, 1.6, 0, 9))
    for p in json.load(open(board, encoding="utf-8")):
        h = next((h for k, h in TALL if k in p["footprint"]), 0)
        if h:
            x0, y0, x1, y1 = p["body"]
            things[p["ref"]] = m.box(x0, x1, y0, y1, m.BOARD, m.BOARD + h)
    bx, by, bw, bh, bt = m.BATTERY
    things["cell"] = m.box(bx - bw / 2, bx + bw / 2, by - bh / 2, by + bh / 2, m.FACE_Z - 0.5 - bt, m.FACE_Z - 0.5)
    for i, (x, y) in enumerate(m.MOTORS):
        things[f"motor {i + 1}"] = m.rod(x, y, 10.0, m.FACE_Z - 2.7, m.FACE_Z)
    if stick:
        s = [v for v in cq.importers.importStep(stick).solids().vals() if v.BoundingBox().xmax < 20]
        for n, (c, deg) in (("left stick", (m.LEFT_STICK, 270)), ("right stick", (m.RIGHT_STICK, 180))):
            things[n] = cq.Workplane(obj=cq.Compound.makeCompound(s)).rotate((0, 0, 0), (0, 0, 1), deg).translate((*c, m.BOARD + 5))
    case = m.parts()
    moved = {}
    for n, p in case.items():
        if n == "trigger_right":
            moved[n + ", pressed"] = p.rotate((*m.PIVOT, 0), (*m.PIVOT, 1), -m.TURN)
        elif n == "bumper_right":
            moved[n + ", pressed"] = p.rotate((0, *m.ROCK), (1, *m.ROCK), 3.0)
        elif n.startswith("cap_"):
            moved[n + ", pressed"] = p.translate((0, 0, -m.GAP - 0.2))
    for n in ("trigger_right, pressed", "bumper_right, pressed"):
        moved[n.replace("right", "left")] = moved[n].mirror("YZ")
    bad = 0
    boxes = {n: p.val().BoundingBox() if p.solids().size() == 1 else p.combine().val().BoundingBox() for n, p in {**things, **case, **moved}.items()}
    every = {**things, **case, **moved}
    for a, b in itertools.combinations(every, 2):
        if a in things and b in things or a.split(",")[0] == b.split(",")[0] or "pressed" in a and "pressed" in b and a[:4] == b[:4] == "cap_":
            continue
        p, q = boxes[a], boxes[b]
        if p.xmax < q.xmin or q.xmax < p.xmin or p.ymax < q.ymin or q.ymax < p.ymin or p.zmax < q.zmin or q.zmax < p.zmin:
            continue
        try:
            r = every[a].intersect(every[b])
            v = sum(s.Volume() for s in r.solids().vals())
        except ValueError:
            v = 0
        if v > TOUCH and not ("pressed" in a + b and a.startswith("SW") and (b.startswith("cap") or b.startswith("bumper"))):
            c = r.combine().val().BoundingBox() if r.solids().size() > 1 else r.val().BoundingBox()
            print(f"{a} and {b}: {v:.2f} mm3 at x {c.xmin:.1f} to {c.xmax:.1f}, y {c.ymin:.1f} to {c.ymax:.1f}, z {c.zmin:.1f} to {c.zmax:.1f}")
            bad += 1
    print(f"{len(every)} bodies, {bad} clashes")
    return bad


if __name__ == "__main__":
    sys.exit(1 if main(*sys.argv[1:]) else 0)
