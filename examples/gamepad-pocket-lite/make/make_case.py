"""The case: two shells, caps, levers, as STEP and STL.    python make_case.py FOLDER      (needs cadquery)

Heights in mm from the back: floor 0 to 1.6, board 2.0 to 3.6, radio board to 5.3, inside of the front 12.4, front 14. The front shell
carries everything that moves (over the battery it is 1.0 thick, for more air between the cell and the pins below it); the board holds it in, the back closes it, seven M2 x 8 self-tapping screws go in from behind.
Made for an ordinary printer with a 0.4 mm nozzle: both shells lie on their outer face, no wall is under 1.2 mm, whatever moves has
0.25 to 0.3 mm of air, no part needs supports."""
import math
import os
import sys

import cadquery as cq

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../design"))
from shape import (BATTERY, BOARD_W, BODY, BUTTONS, DPAD, DPAD_AT, FACE_Z, HALL_R, LEFT_STICK, LIGHT, LOW, MOTORS, R, RADIO,  # noqa: E402
                   RIGHT_STICK, SCREWS, TOP, USB_Z, H, W, WELL)

WALL, BOARD, SPLIT = 1.6, 3.6, 3.6            # the board's top is also where the two shells meet
SWITCH = BOARD + 1.5                          # the top of every switch
GAP = 0.1                                     # a cap floats this much over its switch
PIVOT, TURN = (38.5, 27.6), 13.0              # the trigger's pin and how far it turns, degrees
RECESS, TAPE, SHIELD = 0.6, 0.3, 0.4            # into the front, over the battery; the tape that holds it; the sheet between it and the radio board
ROCK = (29.0, 6.2)                            # the bumper's axis: y, z
BUMPER = (17.2, 33.4)                         # from x to x
MAGNET = (4.0, 2.0, 7.8)                      # diameter, height, its lower face
STICK = (-8.95, 9.25, -9.3, 8.15, 4.85)       # the stick's body from its middle: left, right, lower, upper edge; its height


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


def posts():
    """What holds a stick: a post at each corner of its body, hanging from the front beside the opening. Each keeps the corner from moving
    sideways and lies on top of it; the two at the stick's ears end above them."""
    x0, x1, y0, y1, h = STICK
    out = None
    for cx, cy in (LEFT_STICK, RIGHT_STICK):
        for x, y, low in ((x0, y0, 0.4), (x1, y1, 0.4), (x1, y0, 2.75), (x0, y1, 2.75)):
            sx, sy = (1 if x > 0 else -1), (1 if y > 0 else -1)
            p = box(*sorted((x - 2.0 * sx, x + 1.4 * sx)), *sorted((y - 2.0 * sy, y + 1.4 * sy)), BOARD + low, FACE_Z)
            p = p.cut(box(x0 - 0.2, x1 + 0.2, y0 - 0.2, y1 + 0.2, 0, BOARD + h + 0.2)).cut(rod(0, 0, WELL + 0.2, 0, 20)).translate((cx, cy, 0))
            out = p if out is None else out.union(p)
    return out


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


SPRING = (57.9, 20.0), (-0.05, -0.9987)        # where it touches the trigger, and its direction inwards: past the left stick's opening
SEAT, CUP, LIFT = 7.2, 1.1, 10.1               # from the trigger to the front's seat at rest, how deep the spring sits in each, its height


def spring(d, deg, short=0.0):
    """The spring as a straight rod from cup to cup, with the trigger turned by deg."""
    (sx, sy), (dx, dy) = SPRING
    a = cq.Vector(*turn(sx - CUP * dx, sy - CUP * dy, deg, PIVOT), LIFT)
    b = cq.Vector(sx + (SEAT + CUP) * dx, sy + (SEAT + CUP) * dy, LIFT)
    n = (b - a).normalized()
    return cq.Workplane(obj=cq.Solid.makeCylinder(d / 2, (b - a).Length - 2 * short, a + n * short, n))


def trigger():
    z0, z1 = 6.2, 12.25                      # over the stick's ear
    t = TOP
    body = sector(37, 90, t - 0.7, t + 2.6, z0, z1).union(box(PIVOT[0], W / 2 - TOP + 0.01, H / 2 - 0.7, H / 2 + 2.6, z0, z1))
    body = body.union(rod(*PIVOT, 6.0, BOARD + 0.15, z1)).union(box(PIVOT[0] - 2.2, PIVOT[0] + 3, PIVOT[1], H / 2 + 2.6, z0, z1))
    body = body.edges("|Z").edges(">X").fillet(0.9)
    mx, my = magnet_at()
    body = body.union(rod(mx, my, MAGNET[0] + 2.4, z0, z1)).union(wp(z0).center((mx + 53.5) / 2, (my + 29) / 2).transformed(rotate=(0, 0, math.degrees(math.atan2(29 - my, 53.5 - mx))))
                                                                 .rect(math.hypot(29 - my, 53.5 - mx), 5).extrude(z1 - z0))
    body = body.union(sector(15, 42, t - 3.2, t - 1.9, z0, z1)).union(sector(37, 42, t - 3.2, t, z0, z1))          # the tongue behind the wall: the rest stop
    (sx, sy), (dx, dy) = SPRING
    seat = cq.Workplane(cq.Plane((sx - 2.6 * dx, sy - 2.6 * dy, LIFT), (0, 0, 1), (dx, dy, 0))).rect(4.2, 4.4).extrude(2.6)
    way = cq.Workplane(cq.Plane((sx + 4 * dx, sy + 4 * dy, LIFT), (0, 0, 1), (dx, dy, 0))).circle(1.75).extrude(-CUP - 4)    # the cup, and the spring's way past the tongue
    body = body.union(seat).cut(way).cut(spring(3.5, -TURN, 0.7).rotate((*PIVOT, 0), (*PIVOT, 1), TURN))           # ... also when it is pressed and the spring leans
    return body.cut(rod(*PIVOT, 3.5, 0, 20)).cut(rod(mx, my, MAGNET[0] + 0.2, MAGNET[2], 20))


def bumper():
    (x0, x1), (y, z), top = BUMPER, ROCK, H / 2
    body = box(x0, x1, y - 1.4, top + 2.4, z - 1.0, 12.0).edges(">Y and |X").chamfer(1.0)
    body = body.union(box(R[0] - 3, R[0] + 3, R[1] - 1.6, y, z - 1.0, z + 1.5))
    return body.union(cq.Workplane("YZ", origin=(x0 - 1.8, y, z)).circle(1.0).extrude(x1 - x0 + 3.6))


def cap(name):
    """A button from its switch to 1.5 mm above the face, in a tube 6 mm long, with a rim below so that it can't fall out."""
    x, y = BUTTONS[name]
    small = name in ("SELECT", "START", "HOME")
    d, foot, rim = (5.9 if name == "HOME" else 4.9 if small else 9.0), SWITCH + GAP, 1.0
    low = foot + 0.4
    body = rod(x, y, d, low, BODY + (0.7 if small else 1.5)).edges(">Z").chamfer(0.6).union(rod(x, y, d + 1.4, low, low + rim)).union(rod(x, y, 2.8, foot, low + 1))
    if not small:
        body = body.cut(rod(x, y, 6.4, 0, 12.0).cut(rod(x, y, 3.2, 0, 12.0)))
        body = body.cut(wp(BODY + 1.1).center(x, y).text(name, 5.2, 1.0))                       # the letter, 0.4 mm deep
    return body


def dpad():
    x, y = DPAD
    body = cross(10.5, 3.4, 11.0, BODY + 1.5).edges("|Z").fillet(0.8).edges(">Z").chamfer(0.6).union(cross(11.4, 4.3, 10.2, 11.4))
    body = body.cut(rod(x, y, 7.0, BODY + 0.9, 20))                                             # a dish for the thumb
    for a in range(4):
        px, py = turn(DPAD_AT, 0, 90 * a)
        body = body.union(rod(x + px, y + py, 2.8, SWITCH + GAP, 10.5).union(rod(x + px, y + py, 5.0, SWITCH + 1, 10.5)))
    return body.union(rod(x, y, 4.0, BOARD + GAP, 10.5))                                       # it rocks on this post, so opposite arms can't both go down


def plug():
    """Room for the cable's own collar, up to 12.4 x 6.5 mm, so that the plug goes all the way into the socket."""
    return cq.Workplane("XZ", origin=(0, H / 2 + 1, USB_Z)).rect(13.4, 7.4).extrude(2.0).edges("|Y").fillet(2.5)


def front():
    shell = plate(0, SPLIT, BODY).faces(">Z").edges().chamfer(2.4).cut(plate(-WALL, SPLIT, FACE_Z))
    add = None
    for p in ([rod(x, y, 5.2, SPLIT, FACE_Z) for x, y in SCREWS] + [both(rod(*PIVOT, 3.0, BOARD + 0.1, FACE_Z))]
              + [rod(x, y, d + 2.4, 7.0, FACE_Z) for (x, y), d in [(BUTTONS[n], 9.6) for n in "ABXY"] + [(BUTTONS["SELECT"], 5.5), (BUTTONS["START"], 5.5), (BUTTONS["HOME"], 6.5)]]):
        add = p if add is None else add.union(p)
    bx, by, bw, bh, _ = BATTERY
    tray = box(bx - bw / 2 - 1.6, bx + bw / 2 + 1.6, by - bh / 2 - 1.6, by + bh / 2 + 1.6, 7.0, FACE_Z).cut(box(bx - bw / 2 - 0.4, bx + bw / 2 + 0.4, by - bh / 2 - 0.4, by + bh / 2 + 0.4, 0, FACE_Z))
    tray = tray.cut(box(15, 30, 2, 9, 0, FACE_Z)).cut(box(-8, 8, 20, 30, 0, 9))               # the wire's way out, room for the USB socket
    for x, y in MOTORS:
        add = add.union(rod(x, y, 12.8, 10.2, FACE_Z).cut(rod(x, y, 10.4, 0, FACE_Z)))
    (sx, sy), (dx, dy) = SPRING
    seat = cq.Workplane(cq.Plane((sx + SEAT * dx, sy + SEAT * dy, LIFT), (0, 0, 1), (dx, dy, 0)))
    peg = seat.rect(4.2, 4.4).extrude(2.3).union(box(sx + SEAT * dx - 2.2, sx + SEAT * dx + 2.2, sy + SEAT * dy - 2.2, sy + SEAT * dy - 0.2, LIFT, FACE_Z)).cut(seat.circle(1.75).extrude(CUP)).cut(spring(3.5, -TURN, 0.7))
    add = add.union(tray).union(both(peg)).union(both(box(R[0] - 2, R[0] + 2, R[1] - 1.4, R[1] + 1.0, ROCK[1] + 1.6, FACE_Z)))      # ... and the bumper's rest stop
    add = add.union(rod(*LIGHT, 4.8, 5.4, FACE_Z))                                             # a tube for the light
    x0, x1, y0, y1, h = STICK
    for cx, cy in (LEFT_STICK, RIGHT_STICK):                                                   # nothing into the sticks' own boxes but the posts
        add = add.cut(box(x0 - 0.3, x1 + 0.3, y0 - 0.3, y1 + 0.3, 0, BOARD + h + 0.1).translate((cx, cy, 0))).cut(rod(cx, cy, WELL + 0.2, 0, 20))
    add = add.union(posts())
    shell = shell.union(add.intersect(plate(-WALL / 2, 0, BODY - 0.5)))
    for cx, cy in (LEFT_STICK, RIGHT_STICK):
        shell = shell.cut(rod(cx, cy, WELL, FACE_Z - 0.01, 20))
        shell = shell.cut(cq.Workplane("XY", origin=(cx, cy, BODY - 0.8)).circle(WELL / 2).workplane(offset=0.81).circle(WELL / 2 + 0.8).loft())
    for n in "ABXY":
        shell = shell.cut(rod(*BUTTONS[n], 9.6, 0, 20))
    for n, d in (("SELECT", 5.5), ("START", 5.5), ("HOME", 6.5)):
        shell = shell.cut(rod(*BUTTONS[n], d, 0, 20))
    shell = shell.cut(cross(10.85, 3.75, FACE_Z - 0.01, 20))
    for x, y in SCREWS:
        shell = shell.cut(rod(x, y, 1.7, 0, 10.6))
    shell = shell.cut(rod(*LIGHT, 2.2, 0, 20))
    shell = shell.cut(box(bx - bw / 2 - 0.4, bx + bw / 2 + 0.4, by - bh / 2 - 0.4, by + bh / 2 + 0.4, FACE_Z - 0.01, FACE_Z + RECESS))
    shell = shell.cut(box(-5.1, 5.1, H / 2 - 2.5, H / 2 + 1, 0, USB_Z + 2.4)).cut(plug())
    # the levers' openings in the wall
    x0, x1 = BUMPER
    hole = box(x0 - 0.3, x1 + 0.3, 28.3, 40, 0, FACE_Z).union(box(x0 - 2.2, x1 + 2.2, ROCK[0] - 1.25, ROCK[0] + 1.25, 0, ROCK[1] + 1.25))
    hole = hole.union(box(PIVOT[0] - 3.3, W / 2 - TOP + 0.1, H / 2 - 2.0, 40, 0, FACE_Z)).union(sector(21, 90.5, TOP - 2.0, TOP + 5, 0, FACE_Z))
    return shell.cut(both(hole.cut(both(rod(*PIVOT, 3.0, 0, 20)))))


def back():
    shell = plate(0, 0, SPLIT).faces("<Z").edges().chamfer(2.0).cut(plate(-WALL, WALL, 10))
    edge = BOARD_W / 2
    for x, y in list(SCREWS) + [BUTTONS[n] for n in BUTTONS] + [(s * R[0], R[1]) for s in (-1, 1)] + [(LEFT_STICK[0] + 3, LEFT_STICK[1]), RIGHT_STICK, DPAD]:
        shell = shell.union(rod(x, y, 5.6, 1.0, 2.0 if abs(x) < edge else SPLIT))             # under the board; beside it up to the front's post
    for x, y in SCREWS:
        shell = shell.cut(rod(x, y, 2.4, -1, 5)).cut(rod(x, y, 4.4, -1, 1.3))
    x0, _, y0, y1, _ = STICK
    shell = shell.union(box(LEFT_STICK[0] + x0 - 0.2, -edge - 0.3, LEFT_STICK[1] + y0 + 1, LEFT_STICK[1] + y1 - 1, 1.0, BOARD))    # the left stick hangs 2 mm over the board
    x0, x1 = BUMPER                                                                            # a tooth under each end of the bumpers' axles
    for a, b in ((x0 - 1.9, x0 - 0.6), (x1 + 0.6, x1 + 1.9)):
        shell = shell.union(both(box(a, b, ROCK[0], ROCK[0] + 1.1, 2.0, ROCK[1] - 1.15)))
    shell = shell.cut(box(-5.1, 5.1, H / 2 - 2.5, H / 2 + 1, USB_Z - 2.4, 9)).cut(plug())
    cx, cy, _, h = RADIO
    shell = shell.cut(both(box(6.1, 9.2, cy - h / 2 + 0.3, cy + h / 2 - 0.3, 0.8, 5)))         # the cut ends of the radio board's pins
    shell = shell.cut(both(box(38.5, 46.5, -20.5, -15.5, 0.8, 5)))                             # the motors' wires,
    return shell.cut(box(20.8, 25.2, 2.2, 10.4, 0.8, 5)).cut(box(-21.0, -15.6, 24.2, 28.2, 0.8, 5))        # the battery's, the two reset holes


def shield():
    """A thin sheet under the battery, so that nothing on the radio board can prick it."""
    x, y, w, h, t = BATTERY
    z = FACE_Z + RECESS - TAPE - t
    return box(x - w / 2 - 0.1, x + w / 2 + 0.1, y - h / 2 - 0.1, y + h / 2 + 0.1, z - SHIELD, z)


def parts():
    out = {"front": front(), "back": back(), "dpad": dpad(), "shield": shield(), "trigger_right": trigger(), "bumper_right": bumper()}
    out["trigger_left"], out["bumper_left"] = out["trigger_right"].mirror("YZ"), out["bumper_right"].mirror("YZ")
    for n in BUTTONS:
        if n not in ("UP", "DOWN", "LEFT", "RIGHT"):
            out["cap_" + n] = cap(n)
    return out


def on_the_bed(name, p):
    """The part as the printer should have it: lying on its flat face, nothing hanging."""
    if name != "back" and not name.startswith("bumper"):
        p = p.rotate((0, 0, 0), (1, 0, 0), 180)                       # on its outer face, or the trigger on its flat upper side
    b = p.combine().val().BoundingBox()
    return p.translate((-(b.xmin + b.xmax) / 2, -(b.ymin + b.ymax) / 2, -b.zmin))


if __name__ == "__main__":
    folder = sys.argv[1]
    os.makedirs(os.path.join(folder, "print"), exist_ok=True)
    whole = cq.Assembly()
    for name, p in parts().items():
        solids = p.solids().vals()
        if len(solids) != 1 or not solids[0].isValid():                # a broken solid still exports, with a hole in it
            raise SystemExit(f"{name} is not one sound body")
        print(f"{name}: {len(solids)} piece(s), {sum(s.Volume() for s in solids) / 1000:.2f} cm3", flush=True)
        for where, q in ((folder, p), (os.path.join(folder, "print"), on_the_bed(name, p))):
            cq.exporters.export(q, os.path.join(where, name + ".stl"), tolerance=0.02, angularTolerance=0.15)
        whole.add(p, name=name)
    whole.export(os.path.join(folder, "case.step"))
