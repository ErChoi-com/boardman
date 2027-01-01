"""The gamepad's shape and where everything sits, in mm: x to the right, y up, (0, 0) the middle. The picture, the board and the case
all read it from here."""
import math

W, H = 126.0, 62.0                  # the case, seen from the front
BODY = 14.0                         # its thickness without the sticks
STICKS = 18.3                       # from the back to the top of the sticks: 2.0 floor and gap + 1.6 board + 14.3 stick + 0.4 pad
TOP, LOW = 17.0, 27.0               # corner radii, upper and lower

LEFT_STICK, RIGHT_STICK = (-43.0, 9.0), (23.0, -12.5)
FACE, DPAD = (43.0, 9.0), (-23.0, -12.5)
FACE_AT, DPAD_AT = 7.6, 7.2         # switches from the middle of their group
FLEX = 12.7                         # the middle of the stick's flat cable, aside of its middle: 12.85 in the one 3D model, 12.4 and 12.7 on two built boards
CAP, WELL = 15.0, 23.0              # the stick's cap, its opening in the case
BUTTONS = {"A": (FACE[0], FACE[1] - FACE_AT), "B": (FACE[0] + FACE_AT, FACE[1]), "X": (FACE[0] - FACE_AT, FACE[1]), "Y": (FACE[0], FACE[1] + FACE_AT),
           "UP": (DPAD[0], DPAD[1] + DPAD_AT), "DOWN": (DPAD[0], DPAD[1] - DPAD_AT), "LEFT": (DPAD[0] - DPAD_AT, DPAD[1]), "RIGHT": (DPAD[0] + DPAD_AT, DPAD[1]),
           "SELECT": (-25.0, 17.0), "START": (25.0, 17.0), "HOME": (0.0, -6.0)}
USB = (0.0, H / 2)
BATTERY = (-1.5, 11.5, 36.0, 21.0, 5.8)         # middle, width, height, thickness
RADIO = (0.0, -19.8, 13.0, 18.0)                # the module, its antenna at the lower edge

INSET = 2.2                         # from the case's edge to the board's
FACE_Z = BODY - 1.6                 # the inside of the front, from the back
SCREWS = ((-57.5, 2.0), (57.5, 2.0), (-36.0, -26.0), (36.0, -26.0), (-12.5, 26.5), (12.5, 26.5))
L, R = (-26.0, 24.6), (26.0, 24.6)  # the bumpers' switches
HALL_L, HALL_R = (-50.0, 21.0), (50.0, 21.0)
MOTORS = ((-45.0, -17.0), (45.0, -17.0))

# the board: part -> (x, y, degrees)
PLACE = {"J1": (*(0.0, 26.35), 180), "U3": (RADIO[0], RADIO[1], 180), "M1": (*LEFT_STICK, 270), "M2": (*RIGHT_STICK, 180),
         "J3": (LEFT_STICK[0] - FLEX, LEFT_STICK[1] - 21.0, 180), "J4": (RIGHT_STICK[0] - 21.0, RIGHT_STICK[1] + FLEX, 90),
         **{f"SW{i}": (*BUTTONS[n], 0) for i, n in enumerate(("A", "B", "X", "Y", "UP", "DOWN", "LEFT", "RIGHT"), 1)},
         "SW9": (*L, 0), "SW10": (*R, 0), "SW11": (*BUTTONS["SELECT"], 0), "SW12": (*BUTTONS["START"], 0), "SW13": (*BUTTONS["HOME"], 0),
         "U5": (*HALL_L, 0), "U6": (*HALL_R, 180), "J2": (26.5, 5.5, 270), "M3": (-43.0, -17.0, 0), "M4": (43.0, -17.0, 180), "J5": (-11.0, -13.5, 0),
         "D4": (7.4, 25.3, 0), "D5": (-7.4, 25.3, 0), "U1": (13.5, 17.5, 90), "U2": (-13.5, 17.5, 0), "U4": (-14.0, 9.0, 0), "U7": (7.0, 9.0, 0),
         "Q1": (20.5, 12.5, 0), "Q2": (-38.5, -20.0, 0), "Q3": (38.5, -20.0, 180), "D6": (-43.5, -21.0, 0), "D7": (43.5, -21.0, 180),
         "R15": (-35.2, -20.0, 90), "R16": (35.2, -20.0, 90), "C20": (-53.7, 21.0, 90), "C21": (53.7, 21.0, 90), "R13": (-46.1, 21.95, 0), "R14": (46.1, 21.95, 180),
         "C18": (-55.0, -15.8, 0), "C19": (-2.2, 2.2, 180), "C11": (-0.7, -9.3, 90), "C10": (-3.4, -9.3, 180),
         "C14": (8.6, -22.3, 0), "C15": (8.6, -21.0, 0), "C22": (8.6, -17.2, 0), "C5": (8.6, -14.7, 0), "C23": (8.6, -13.4, 0), "R8": (8.6, -12.1, 0), "R7": (8.6, -10.9, 180),
         "R18": (-8.3, -10.6, 90), "R1": (3.3, 19.9, 90), "R2": (-3.3, 19.9, 90), "D2": (-1.4, 18.9, 90), "D3": (1.4, 18.9, 90), "D1": (7.4, 21.2, 90), "TH1": (0.0, 13.5, 0),
         "C1": (9.8, 18.2, 180), "R3": (10.4, 16.5, 180), "C2": (13.5, 13.7, 270), "R5": (15.3, 14.2, 270), "C3": (13.7, 21.3, 90), "C4": (15.3, 21.3, 90), "R17": (11.9, 21.1, 90),
         # placed by the tools, kept so that the board comes out the same again
         "C6": (-10.75, 18.00, 90), "C7": (-16.50, 16.50, 90), "C8": (-16.00, 11.50, 180), "C9": (-13.50, 11.50, 180), "C12": (8.25, 6.25, 0), "C13": (4.00, 9.25, 90),
         "C16": (3.50, -9.25, 0), "C17": (0.75, -9.00, 90), "C24": (-8.00, -14.00, 270), "R6": (16.50, 26.50, 90), "R9": (-12.00, 1.25, 90), "R10": (-4.75, 15.00, 90),
         "R11": (2.50, 6.25, 0), "R12": (5.75, 6.25, 180),
         **{f"H{i}": (x, y, 0) for i, (x, y) in enumerate(SCREWS, 1)}}


def outline(grow=0.0, n=24):
    """The case's edge as points, anticlockwise from the lower right."""
    w, h = W / 2 + grow, H / 2 + grow
    pts = []
    for cx, cy, r, a0 in ((w - LOW, -h + LOW, LOW, -90), (w - TOP, h - TOP, TOP, 0), (-w + TOP, h - TOP, TOP, 90), (-w + LOW, -h + LOW, LOW, 180)):
        pts += [(cx + r * math.cos(math.radians(a0 + 90 * k / n)), cy + r * math.sin(math.radians(a0 + 90 * k / n))) for k in range(n + 1)]
    return pts
