"""The case: two shells, caps, levers, as STEP and STL.    python make_case.py FOLDER      (needs cadquery)

Heights in mm from the back: floor 0 to 1.6, board 2.0 to 3.6, inside of the front 12.4, front 14. The front shell carries everything
that moves; the board holds it in, the back closes it, six M2 x 8 self-tapping screws go in from behind."""
import math
import os
import sys

import cadquery as cq

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../design"))
from shape import BATTERY, BODY, BUTTONS, DPAD, DPAD_AT, FACE_Z, HALL_R, LEFT_STICK, LOW, MOTORS, R, RIGHT_STICK, SCREWS, TOP, H, W, WELL  # noqa: E402

WALL, BOARD, SPLIT = 1.6, 3.6, 3.6            # the board's top is also where the two shells meet
SKRB, TS = BOARD + 0.55, BOARD + 2.0          # the tops of the two kinds of switch
GAP = 0.1                                     # a cap floats this much over its switch
PIVOT, TURN = (38.5, 27.6), 13.0              # the trigger's pin and how far it turns, degrees
ROCK = (29.6, 5.4)                            # the bumper's axis: y, z
BUMPER = (17.2, 33.4)                         # from x to x
MAGNET = (4.0, 2.0, 7.8)                      # diameter, height, its lower face
EARS = ((11.05, -7.05), (-7.0, 9.15))         # the stick's two ears, before it is turned


def wp(z=0.0):
    return cq.Workplane("XY", origin=(0, 0, z))


def rod(x, y, d, z0, z1):
    return wp(z0).center(x, y).circle(d / 2).extrude(z1 - z0)


def box(x0, x1, y0, y1, z0, z1):
    return wp(z0).center((x0 + x1) / 2, (y0 + y1) / 2).rect(x1 - x0, y1 - y0).extrude(z1 - z0)


def plate(grow, z0, z1):
    """The case's outline, grown or shrunk, as a slab: true arcs, so that the edges can be rounded."""
    w, h, t, b, c = W / 2 + grow, H / 2 + grow, TOP + grow, LOW + grow, math.sqrt(0.5)
    path = (wp(z0).moveTo(-w + b, -h).lineTo(w - b, -h).threePointArc((w - b + b * c, -h + b - b * c), (w, -h + b)).lineTo(w, h - t)
            .threePointArc((w - t + t * c, h - t + t * c), (w - t, h)).lineTo(-w + t, h).threePointArc((-w + t - t * c, h - t + t * c), (-w, h - t))
            .lineTo(-w, -h + b).threePointArc((-w + b - b * c, -h + b - b * c), (-w + b, -h)).close())
    return path.extrude(z1 - z0)


def both(part):
    return part.union(part.mirror("YZ"))


def turn(x, y, deg, about=(0.0, 0.0)):
    a = math.radians(deg)
    dx, dy = x - about[0], y - about[1]
    return about[0] + dx * math.cos(a) - dy * math.sin(a), about[1] + dx * math.sin(a) + dy * math.cos(a)


def ears():
    for (cx, cy), deg in ((LEFT_STICK, 270), (RIGHT_STICK, 180)):
        for e in EARS:
            x, y = turn(*e, deg)
            yield cx, cy, cx + x, cy + y


def cross(arm, half, z0, z1):
    x, y = DPAD
    return box(x - arm, x + arm, y - half, y + half, z0, z1).union(box(x - half, x + half, y - arm, y + arm, z0, z1))


def sector(a0, a1, r0, r1, z0, z1):
    """A piece of the upper right corner's ring, between two angles."""
    c = (W / 2 - TOP, H / 2 - TOP)
    p = [(c[0] + r * math.cos(math.radians(a)), c[1] + r * math.sin(math.radians(a))) for r, a in ((r1, a0), (r1, (a0 + a1) / 2), (r1, a1), (r0, a1), (r0, (a0 + a1) / 2), (r0, a0))]
    return wp(z0).moveTo(*p[0]).threePointArc(p[1], p[2]).lineTo(*p[3]).threePointArc(p[4], p[5]).close().extrude(z1 - z0)


def magnet_at(deg=0.0):
    """The magnet's middle: pressed (deg = -TURN) it stops 1.2 mm beside the sensor, on the line it moves along."""
    dx, dy = HALL_R[0] - PIVOT[0], HALL_R[1] - PIVOT[1]
    n = math.hypot(dx, dy)
    pressed = HALL_R[0] - 1.2 * dy / n, HALL_R[1] + 1.2 * dx / n
    return turn(*pressed, TURN + deg, PIVOT)


SPRING = (57.2, 20.0), (-0.376, -0.926)      # where it touches the trigger, and its direction inwards
SEAT, LIFT = 8.0, 10.1                         # its length when the trigger rests, its height: over the left stick's body


def trigger():
    z0, z1 = 5.3, 12.25
    t = TOP
    body = sector(37, 90, t - 0.7, t + 2.6, z0, z1).union(box(PIVOT[0], W / 2 - TOP + 0.01, H / 2 - 0.7, H / 2 + 2.6, z0, z1))
    body = body.union(rod(*PIVOT, 6.0, BOARD + 0.15, z1)).union(box(PIVOT[0] - 2.2, PIVOT[0] + 3, PIVOT[1], H / 2 + 2.6, z0, z1))
    body = body.edges("|Z").edges(">X").fillet(0.9)
    mx, my = magnet_at()
    body = body.union(rod(mx, my, MAGNET[0] + 2.4, z0, z1)).union(wp(z0).center((mx + 53.5) / 2, (my + 29) / 2).transformed(rotate=(0, 0, math.degrees(math.atan2(29 - my, 53.5 - mx))))
                                                                 .rect(math.hypot(29 - my, 53.5 - mx), 5).extrude(z1 - z0))
    body = body.union(sector(15, 42, t - 3.2, t - 1.9, z0, z1)).union(sector(37, 42, t - 3.2, t, z0, z1))          # the tongue behind the wall: the rest stop
    (sx, sy), (dx, dy) = SPRING
    seat = cq.Workplane(cq.Plane((sx - 2.4 * dx, sy - 2.4 * dy, LIFT), (0, 0, 1), (dx, dy, 0))).circle(2.0).extrude(2.4)
    body = body.union(seat).union(cq.Workplane(cq.Plane((sx, sy, LIFT), (0, 0, 1), (dx, dy, 0))).circle(1.35).extrude(1.5))
    return body.cut(rod(*PIVOT, 3.25, 0, 20)).cut(rod(mx, my, MAGNET[0] + 0.1, MAGNET[2], 20))


def bumper():
    (x0, x1), (y, z), top = BUMPER, ROCK, H / 2
    body = box(x0, x1, y - 1.4, top + 2.4, z - 1.2, 12.0).edges(">Y and |X").fillet(1.0)
    body = body.union(box(R[0] - 3, R[0] + 3, R[1] - 1.6, y, z - 0.5, z + 1.5)).union(rod(*R, 2.4, SKRB + GAP, z))
    return body.union(cq.Workplane("YZ", origin=(x0 - 1.3, y, z)).circle(0.9).extrude(x1 - x0 + 2.6))


def cap(name):
    """A button from its switch to 1.5 mm above the face, in a tube 6 mm long, with a rim below so that it can't fall out."""
    x, y = BUTTONS[name]
    small = name in ("SELECT", "START", "HOME")
    d, foot, rim = (6.0 if name == "HOME" else 5.0 if small else 9.2), (TS if small else SKRB) + GAP, 1.0
    low = foot + 0.4
    body = rod(x, y, d, low, BODY + (0.7 if small else 1.5)).edges(">Z").fillet(0.6).union(rod(x, y, d + 1.2, low, low + rim)).union(rod(x, y, 2.6, foot, low + 1))
    if not small:
        body = body.cut(rod(x, y, 6.8, 0, 12.0).cut(rod(x, y, 3.2, 0, 12.0)))
        body = body.cut(wp(BODY + 1.1).center(x, y).text(name, 5.2, 1.0))                       # the letter, 0.4 mm deep
    return body


def dpad():
    x, y = DPAD
    body = cross(10.6, 3.5, 11.0, BODY + 1.5).edges("|Z").fillet(0.5).edges(">Z").fillet(0.6).union(cross(11.4, 4.3, 10.2, 11.4))
    body = body.cut(rod(x, y, 7.0, BODY + 0.9, 20))                                             # a dish for the thumb
    for a in range(4):
        px, py = turn(DPAD_AT, 0, 90 * a)
        body = body.union(rod(x + px, y + py, 2.6, SKRB + GAP, 10.5).union(rod(x + px, y + py, 5.0, SKRB + 1, 10.5)))
    return body.union(rod(x, y, 4.0, BOARD + GAP, 10.5))                                       # it rocks on this post, so opposite arms can't both go down


def plug():
    """Room for the cable's own collar, up to 12.4 x 6.5 mm, so that the plug goes all the way into the socket."""
    return cq.Workplane("XZ", origin=(0, H / 2 + 1, BOARD + 1.6)).rect(13.2, 7.2).extrude(2.0).edges("|Y").fillet(2.5)


def front():
    shell = plate(0, SPLIT, BODY).faces(">Z").edges().fillet(3.0).cut(plate(-WALL, SPLIT, FACE_Z))
    add = None
    for p in ([rod(x, y, 4.8, SPLIT, FACE_Z) for x, y in SCREWS] + [both(rod(*PIVOT, 3.0, BOARD + 0.1, FACE_Z))]
              + [rod(x, y, d + 2.0, z, FACE_Z) for (x, y), d, z in [(BUTTONS[n], 9.2, 6.2) for n in "ABXY"]
                 + [(BUTTONS["SELECT"], 5.0, 7.6), (BUTTONS["START"], 5.0, 7.6), (BUTTONS["HOME"], 6.0, 7.6)]]):
        add = p if add is None else add.union(p)
    for cx, cy, x, y in ears():                                                                # a shoulder on the stick's ear, a pin through it into the board
        add = add.union(rod(x, y, 3.4, BOARD + 2.5, FACE_Z).cut(rod(cx, cy, 21.4, 0, 20))).union(rod(x, y, 1.4, 2.4, BOARD + 3.4))
    bx, by, bw, bh, _ = BATTERY
    tray = box(bx - bw / 2 - 1.4, bx + bw / 2 + 1.4, by - bh / 2 - 1.4, by + bh / 2 + 1.4, 6.4, FACE_Z).cut(box(bx - bw / 2 - 0.4, bx + bw / 2 + 0.4, by - bh / 2 - 0.4, by + bh / 2 + 0.4, 0, FACE_Z))
    tray = tray.cut(box(15, 30, 2, 9, 0, FACE_Z)).cut(box(-8, 8, 20, 30, 0, 9))               # the wire's way out, room for the USB socket
    for x, y in MOTORS:
        add = add.union(rod(x, y, 12.4, 10.2, FACE_Z).cut(rod(x, y, 10.3, 0, FACE_Z)))
    (sx, sy), (dx, dy) = SPRING
    seat = cq.Workplane(cq.Plane((sx + SEAT * dx, sy + SEAT * dy, LIFT), (0, 0, 1), (dx, dy, 0)))
    peg = seat.rect(5.4, 4.0).extrude(1.6).union(seat.circle(1.35).extrude(-1.5)).union(box(sx + SEAT * dx - 2.2, sx + SEAT * dx + 1.2, sy + SEAT * dy - 1.9, sy + SEAT * dy - 0.3, 8.4, FACE_Z))
    add = add.union(tray).union(both(peg)).union(both(box(R[0] - 2, R[0] + 2, R[1] - 1.4, R[1] + 1.0, ROCK[1] + 1.6, FACE_Z)))      # ... and the bumper's rest stop
    for s in (-1, 1):
        add = add.union(rod(s * 7.4, 25.3, 4.2, 5.4, FACE_Z))                                  # a tube for each light
    for cx, cy, deg in ((*LEFT_STICK, 270), (*RIGHT_STICK, 180)):                              # nothing into the stick's own box
        add = add.cut(box(-9.1, 9.5, -9.5, 8.4, 0, 8.4).rotate((0, 0, 0), (0, 0, 1), deg).translate((cx, cy, 0)))
    shell = shell.union(add.intersect(plate(-WALL / 2, 0, BODY - 0.5)))
    for cx, cy in (LEFT_STICK, RIGHT_STICK):
        shell = shell.cut(rod(cx, cy, WELL, FACE_Z - 0.01, 20))
        shell = shell.cut(cq.Workplane("XY", origin=(cx, cy, BODY - 0.8)).circle(WELL / 2).workplane(offset=0.81).circle(WELL / 2 + 0.8).loft())
    for n in "ABXY":
        shell = shell.cut(rod(*BUTTONS[n], 9.6, 0, 20))
    for n, d in (("SELECT", 5.4), ("START", 5.4), ("HOME", 6.4)):
        shell = shell.cut(rod(*BUTTONS[n], d, 0, 20))
    shell = shell.cut(cross(10.9, 3.8, FACE_Z - 0.01, 20))
    for x, y in SCREWS:
        shell = shell.cut(rod(x, y, 1.6, 0, 10.6))
    for s in (-1, 1):
        shell = shell.cut(rod(s * 7.4, 25.3, 1.9, 0, 20))
    usb = cq.Workplane("XZ", origin=(0, H / 2 + 1, BOARD + 1.6)).rect(9.8, 4.0).extrude(4)
    shell = shell.cut(usb).cut(box(-4.9, 4.9, H / 2 - 2.5, H / 2 + 1, 0, BOARD + 1.6)).cut(plug())
    # the levers' openings in the wall
    x0, x1 = BUMPER
    hole = box(x0 - 0.3, x1 + 0.3, 28.3, 40, 0, FACE_Z).union(box(x0 - 1.7, x1 + 1.7, ROCK[0] - 1.1, ROCK[0] + 1.1, 0, ROCK[1] + 1.1).intersect(plate(-0.4, 0, 20)))
    hole = hole.union(box(PIVOT[0] - 3.3, W / 2 - TOP + 0.1, H / 2 - 2.0, 40, 0, FACE_Z)).union(sector(21, 90.5, TOP - 2.0, TOP + 5, 0, FACE_Z))
    return shell.cut(both(hole.cut(both(rod(*PIVOT, 3.0, 0, 20)))))


def back():
    shell = plate(0, 0, SPLIT).faces("<Z").edges().fillet(3.0).cut(plate(-WALL, WALL, 10))
    for x, y in list(SCREWS) + [BUTTONS[n] for n in BUTTONS] + [(s * R[0], R[1]) for s in (-1, 1)] + [LEFT_STICK, RIGHT_STICK, DPAD]:
        shell = shell.union(rod(x, y, 5.6, 1.0, 2.0))
    for x, y in SCREWS:
        shell = shell.cut(rod(x, y, 2.3, -1, 5)).cut(rod(x, y, 4.3, -1, 1.0))
    shell = shell.cut(box(-5.6, 5.6, 20.5, 29.2, 0.8, 5)).cut(box(-4.9, 4.9, H / 2 - 2.5, H / 2 + 1, 2.0, 5))     # the USB socket's legs; its opening
    shell = shell.cut(plug())
    return shell.cut(both(box(40, 48, -20, -14, 0.8, 5))).cut(box(-13, -9, -26, -12, 0.8, 5))                     # the motors' wires, the programming holes


def parts():
    out = {"front": front(), "back": back(), "dpad": dpad(), "trigger_right": trigger(), "bumper_right": bumper()}
    out["trigger_left"], out["bumper_left"] = out["trigger_right"].mirror("YZ"), out["bumper_right"].mirror("YZ")
    for n in BUTTONS:
        if n not in ("UP", "DOWN", "LEFT", "RIGHT"):
            out["cap_" + n] = cap(n)
    return out


if __name__ == "__main__":
    folder = sys.argv[1]
    os.makedirs(folder, exist_ok=True)
    whole = cq.Assembly()
    for name, p in parts().items():
        solids = p.solids().vals()
        print(f"{name}: {len(solids)} piece(s), {sum(s.Volume() for s in solids) / 1000:.2f} cm3", flush=True)
        cq.exporters.export(p, os.path.join(folder, name + ".step"))
        cq.exporters.export(p, os.path.join(folder, name + ".stl"), tolerance=0.03, angularTolerance=0.2)
        whole.add(p, name=name)
    whole.export(os.path.join(folder, "case.step"))
