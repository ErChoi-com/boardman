"""Words on the silkscreen where they help a person with a soldering iron: each at the free spot nearest its part.

  python labels.py BOARD.kicad_pcb

The part references go: with this many parts on both sides there is no room for them (the Fab layer still has them all)."""
import math
import sys

import pcbnew

HIGH, LINE = 1.0, 0.15                  # mm: letters and their stroke
STEP, REACH = 0.1, (2.2, 4.0)           # mm: the grid spots are tried on, and how far from the part at most
WORDS = {"TP1": "BAT+", "TP2": "BAT-", "J3": "RC", "J4": "GPS", "J5": "VTX", "J2": "CAN", "J6": "ESC", "J7": "M5-8",
         "TP8": "BZ+", "TP9": "BZ-", "TP10": "5V", "TP11": "LED", "TP12": "G", "JP1": "VBAT", "JP2": "120R", "SW1": "BOOT"}
SHORT = {"TP1": "+", "TP2": "-", "JP1": "VB", "J5": "TV", "TP8": "BZ", "TP9": "BZ", "TP11": "L"}      # when the word finds no room


def boxes(b, back):
    """What a word on this side may not touch, as (left, top, right, bottom) in mm with the gap it wants."""
    copper, silk, court = (pcbnew.B_Cu, pcbnew.B_SilkS, pcbnew.B_CrtYd) if back else (pcbnew.F_Cu, pcbnew.F_SilkS, pcbnew.F_CrtYd)
    out = []
    for f in b.GetFootprints():
        out += [(p.GetBoundingBox(), 0.15) for p in f.Pads() if p.IsOnLayer(copper) or p.HasHole()]
        out += [(g.GetBoundingBox(), 0.12) for g in f.GraphicalItems() if g.GetLayer() == silk]
        if f.IsFlipped() == back and not f.GetReference().startswith(("TP", "H")):
            f.BuildCourtyardCaches()
            if f.GetCourtyard(court).OutlineCount():
                out.append((f.GetCourtyard(court).BBox(), 0.0))
    return [(x.GetX() / 1e6 - g, x.GetY() / 1e6 - g, x.GetRight() / 1e6 + g, x.GetBottom() / 1e6 + g) for x, g in out]


class Side:
    def __init__(self, b, back):
        self.b, self.back, self.taken = b, back, boxes(b, back)
        e = b.GetBoardEdgesBoundingBox()
        self.edge = (e.GetX() / 1e6 + 0.45, e.GetY() / 1e6 + 0.45, e.GetRight() / 1e6 - 0.45, e.GetBottom() / 1e6 - 0.45)

    def free(self, r):
        left, top, right, bottom = self.edge
        if r[0] < left or r[1] < top or r[2] > right or r[3] > bottom:
            return False
        for x in (r[0], r[2]):          # the board's round corners
            for y in (r[1], r[3]):
                dx, dy = max(left + 2.6 - x, x - right + 2.6), max(top + 2.6 - y, y - bottom + 2.6)
                if dx > 0 and dy > 0 and math.hypot(dx, dy) > 2.5:
                    return False
        return not any(r[0] < o[2] and r[2] > o[0] and r[1] < o[3] and r[3] > o[1] for o in self.taken)

    def text(self, word, x=0.0, y=0.0, angle=0):
        t = pcbnew.PCB_TEXT(self.b)
        t.SetText(word)
        t.SetLayer(pcbnew.B_SilkS if self.back else pcbnew.F_SilkS)
        t.SetTextSize(pcbnew.VECTOR2I(int(HIGH * 1e6), int(HIGH * 1e6)))
        t.SetTextThickness(int(LINE * 1e6))
        t.SetMirrored(self.back)
        t.SetTextAngleDegrees(angle)
        t.SetPosition(pcbnew.VECTOR2I(int(x * 1e6), int(y * 1e6)))
        return t

    def put(self, word, at, reach, half=(0.0, 0.0), angles=(0, 90)):
        """The word at the free spot nearest the box of half that size round `at`; the distance, or None with no room."""
        best, n = None, int(reach / STEP)
        for angle in angles:
            q = self.text(word, angle=angle).GetBoundingBox()
            w, h = q.GetWidth() / 2e6 - 0.05, q.GetHeight() / 2e6 - 0.05
            w, h = (w - 0.15, h) if angle else (w, h - 0.15)        # KiCad's box leaves room for letters that hang down
            for i in range(-n, n + 1):
                for j in range(-n, n + 1):
                    x, y = at[0] + i * STEP, at[1] + j * STEP
                    far = max(abs(x - at[0]) - half[0], 0) + max(abs(y - at[1]) - half[1], 0) + (0.3 if angle else 0)
                    if (best is None or far < best[0]) and self.free((x - w, y - h, x + w, y + h)):
                        best = (far, x, y, angle, (x - w, y - h, x + w, y + h))
        if best is None:
            return None
        self.b.Add(self.text(word, *best[1:4]))
        x0, y0, x1, y1 = best[4]
        self.taken.append((x0 - 0.8, y0 - 0.8, x1 + 0.8, y1 + 0.8))       # a letter's width between two words, or they read as one
        return round(best[0], 1)


def main(path):
    b = pcbnew.LoadBoard(path)
    for f in b.GetFootprints():
        f.Reference().SetVisible(False)
        f.Value().SetVisible(False)
    front, back = Side(b, False), Side(b, True)
    for ref, word in WORDS.items():
        f = b.FindFootprintByReference(ref)
        f.BuildCourtyardCaches()
        c = f.GetCourtyard(pcbnew.B_CrtYd if f.IsFlipped() else pcbnew.F_CrtYd).BBox()
        at, half = (c.Centre().x / 1e6, c.Centre().y / 1e6), (c.GetWidth() / 2e6, c.GetHeight() / 2e6)
        for w, more in ((word, REACH[0]), (SHORT.get(ref, word), REACH[0]), (word, REACH[1])):
            off = (back if f.IsFlipped() else front).put(w, at, max(half) + more, half)
            if off is not None:
                break
        print(ref, w, "no room" if off is None else f"{off} mm away")
    e = b.GetBoardEdgesBoundingBox()
    front.put("FRONT>", (e.GetX() / 1e6 + 18, e.GetY() / 1e6 + 4), 16, angles=(90,))
    pcbnew.SaveBoard(path, b)


if __name__ == "__main__":
    main(sys.argv[1])
