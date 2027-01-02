"""The gamepad's shape and where everything sits, in mm: x to the right, y up, (0, 0) the middle. The picture, the board and the case
all read it from here."""
import math

W, H = 126.0, 62.0                  # the case, seen from the front
BODY = 14.0                         # its thickness without the sticks
STICKS = 18.3                       # from the back to the top of the sticks: 2.0 floor and gap + 1.6 board + 14.3 stick + 0.4 pad
TOP, LOW = 17.0, 27.0               # corner radii, upper and lower

LEFT_STICK, RIGHT_STICK = (-43.0, 10.5), (23.0, -11.0)
FACE, DPAD = (39.2, 9.0), (-23.0, -15.6)
FACE_AT, DPAD_AT = 7.6, 7.2         # switches from the middle of their group
FLEX = 12.7                         # the middle of the stick's flat cable, aside of its middle: 12.85 in the one 3D model, 12.4 and 12.7 on two built boards
CAP, WELL = 15.0, 23.0              # the stick's cap, its opening in the case
BUTTONS = {"A": (FACE[0], FACE[1] - FACE_AT), "B": (FACE[0] + FACE_AT, FACE[1]), "X": (FACE[0] - FACE_AT, FACE[1]), "Y": (FACE[0], FACE[1] + FACE_AT),
           "UP": (DPAD[0], DPAD[1] + DPAD_AT), "DOWN": (DPAD[0], DPAD[1] - DPAD_AT), "LEFT": (DPAD[0] - DPAD_AT, DPAD[1]), "RIGHT": (DPAD[0] + DPAD_AT, DPAD[1]),
           "SELECT": (-25.0, 17.0), "START": (25.0, 17.0), "HOME": (0.0, -18.5)}          # HOME keeps well clear of the antenna
# the radio board lies on ours: its middle, width, height. Its USB socket hangs 1.3 mm over its upper edge and sits in a notch of ours
RADIO = (0.0, 12.1, 17.8, 33.0)
NOTCH = (6.35, 19.8)                # half its width, its lower edge
ANTENNA = (6.0, -13.0, -0.4)        # no copper here: half the width, from y to y. The antenna itself ends at -4.4
USB_Z = 4.9                         # the socket's middle above the back: 3.6 + 0.1 + half of 1.6 + 0.4. MEASURE your radio board, see README
BATTERY = (0.0, 12.8, 37.6, 20.8, 5.6)           # middle, width, height, thickness: between the USB socket and the antenna. Real "552035" cells come up to 37.5 x 21 x 5.7

INSET = 2.2                         # from the case's edge to the board's
BOARD_W = 99.8                      # JLCPCB's cheap boards end at 100
FACE_Z = BODY - 1.6                 # the inside of the front, from the back
SCREWS = ((-12.5, 26.5), (12.5, 26.5), (0.0, -26.6), (-57.3, 1.0), (57.3, 1.0), (-53.2, -18.0), (53.2, -18.0))      # the first three go through the board
L, R = (-26.0, 24.4), (26.0, 24.4)  # the bumpers' switches
HALL_L, HALL_R = (-46.6, 21.6), (46.6, 21.6)
MOTORS = ((-44.5, -10.0), (44.5, -10.0))
LIGHT = (8.0, -9.6)

# the board: part -> (x, y, degrees)
PLACE = {"U3": (RADIO[0], RADIO[1], 0), "M1": (*LEFT_STICK, 0), "M2": (*RIGHT_STICK, 0),
         "J3": (LEFT_STICK[0] + 21.0, LEFT_STICK[1] - FLEX, 270), "J4": (RIGHT_STICK[0] + 21.0, RIGHT_STICK[1] - FLEX, 270),
         **{f"SW{i}": (*BUTTONS[n], 90 if n in "BX" else 0) for i, n in enumerate(("A", "B", "X", "Y", "UP", "DOWN", "LEFT", "RIGHT"), 1)},
         "SW9": (*L, 0), "SW10": (*R, 0), "SW11": (*BUTTONS["SELECT"], 0), "SW12": (*BUTTONS["START"], 0), "SW13": (*BUTTONS["HOME"], 0),
         "U5": (*HALL_L, 0), "U6": (*HALL_R, 180), "U8": (-15.5, 9.5, 0), "D5": (*LIGHT, 90),
         "J2": (23.0, 4.5, 90), "Q1": (16.0, 20.0, 0), "M3": (-44.0, -18.0, 0), "M4": (44.0, -17.5, 180),
         "C20": (-42.0, 22.3, 0), "R13": (-37.5, 22.3, 0), "C21": (42.0, 22.3, 180), "R14": (37.5, 22.3, 180),                              # triggers
         "C12": (-12.6, 17.0, 180), "C23": (-12.6, 19.9, 180), "C16": (-12.6, 22.8, 180), "C22": (-17.6, 17.0, 0), "C17": (-17.6, 19.9, 0),       # round the switch chip
         "C14": (-22.4, 11.0, 0), "C15": (-22.4, 8.0, 0), "R1": (-27.4, 12.8, 0), "R3": (-27.4, 10.2, 0), "R5": (-27.4, 7.6, 0),             # left pair
         "R2": (13.0, 6.0, 0), "R4": (13.0, 3.4, 0), "R6": (13.0, 0.8, 0), "C18": (-15.5, 0.8, 0), "C19": (39.4, -20.4, 0),                   # right pair, stick supplies
         "C1": (12.0, 20.0, 90), "C10": (12.6, 16.4, 0), "R7": (13.0, 13.8, 0), "R8": (13.0, 11.2, 0), "C5": (13.0, 8.6, 0),                    # battery
         "J5": (-17.0, 26.2, 270), "R10": (11.6, -9.6, 90),
         "D6": (-39.0, -11.0, 90), "Q2": (-45.0, -12.0, 0), "R15": (-45.0, -8.2, 0), "D7": (37.0, -14.5, 90), "Q3": (43.0, -11.6, 180), "R16": (44.0, -7.6, 180), "C2": (38.2, -7.6, 0),
         **{f"H{i}": (x, y, 0) for i, (x, y) in enumerate(SCREWS[:3], 1)}}


def outline(grow=0.0, n=24):
    """The case's edge as points, anticlockwise from the lower right."""
    w, h = W / 2 + grow, H / 2 + grow
    pts = []
    for cx, cy, r, a0 in ((w - LOW, -h + LOW, LOW, -90), (w - TOP, h - TOP, TOP, 0), (-w + TOP, h - TOP, TOP, 90), (-w + LOW, -h + LOW, LOW, 180)):
        pts += [(cx + r * math.cos(math.radians(a0 + 90 * k / n)), cy + r * math.sin(math.radians(a0 + 90 * k / n))) for k in range(n + 1)]
    return pts


def board_edge():
    """Our board: the case's edge, cut at 100 mm, with the notch for the radio board's USB socket."""
    half, (nx, ny) = BOARD_W / 2, NOTCH
    pts = []
    for x, y in outline(-INSET, 48):
        p = (max(-half, min(half, x)), y)
        if not pts or math.dist(p, pts[-1]) > 0.05:
            pts.append(p)
    top = max(y for _, y in pts)
    i = next(k for k, (x, y) in enumerate(pts) if x < 0 and abs(y - top) < 1e-6)
    return pts[:i] + [(nx, top), (nx, ny), (-nx, ny), (-nx, top)] + pts[i:]
