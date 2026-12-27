"""How wide KiCad draws a text, and where a schematic page's frame and title block are.

The widths are the advance of each character in KiCad's stroke font, in units of the text size,
measured once with KiCad 10.0.9 (the bounding box of a text with and without the character), and
the whole width set against the ink of plotted sheets. The
flat guesses used before (0.72 or 0.8 of the size per character) came out a fifth too narrow:
'SWDIO' at 1.27 mm is 6.1 mm wide, not 4.6, so a label could reach a wire the check called clear.

The page geometry is KiCad's default drawing sheet: a frame 10 mm from the paper's edge, 2 mm
thick, and a title block 108 x 32 mm in the bottom right corner of it. A project with its own
drawing sheet file is not read.
"""
from __future__ import annotations

import re

_ADVANCE = {" ": 0.76, "!": 0.48, '"': 0.76, "#": 1.0, "$": 0.95, "%": 1.14, "&": 1.24, "'": 0.48, "(": 0.67,
            ")": 0.67, "*": 0.76, "+": 1.24, ",": 0.48, "-": 1.24, ".": 0.48, "/": 1.05, "0": 0.95, "1": 0.95,
            "2": 0.95, "3": 0.95, "4": 0.95, "5": 0.95, "6": 0.95, "7": 0.95, "8": 0.95, "9": 0.95, ":": 0.48,
            ";": 0.48, "<": 1.24, "=": 1.24, ">": 1.24, "?": 0.86, "@": 1.29, "A": 0.86, "B": 1.0, "C": 1.0,
            "D": 1.0, "E": 0.9, "F": 0.86, "G": 1.0, "H": 1.05, "I": 0.48, "J": 0.76, "K": 1.0, "L": 0.81,
            "M": 1.14, "N": 1.05, "O": 1.05, "P": 1.0, "Q": 1.05, "R": 1.0, "S": 0.95, "T": 0.76, "U": 1.05,
            "V": 0.86, "W": 1.14, "X": 0.95, "Y": 0.86, "Z": 0.95, "[": 0.67, "\\": 0.67, "]": 0.67, "^": 0.57,
            "_": 0.76, "`": 0.38, "a": 0.9, "b": 0.9, "c": 0.86, "d": 0.9, "e": 0.86, "f": 0.57, "g": 0.9,
            "h": 0.9, "i": 0.48, "j": 0.48, "k": 0.81, "l": 0.52, "m": 1.33, "n": 0.9, "o": 0.9, "p": 0.9,
            "q": 0.9, "r": 0.62, "s": 0.81, "t": 0.57, "u": 0.9, "v": 0.76, "w": 1.05, "x": 0.81, "y": 0.76,
            "z": 0.81, "{": 0.67, "|": 0.95, "}": 0.67, "~": 0.71}
_WIDE = 1.05           # a character not in the table (outside ASCII): as wide as a wide capital
_END = -0.02           # the ink ends before the last character's advance does. On plotted sheets the sum of the
#                        advances is 0.39 to 0.64 of the size wider than the ink, but a left- or right-justified
#                        text starts a fifth of its size after its anchor, so the box keeps that much at its end
DESCENDERS = set("gjpqy,;µ_")
_MARKUP = re.compile(r"[~_^]\{([^{}]*)\}")   # overbar, subscript, superscript: the braces are not drawn


def text_width(text: str, size_mm: float = 1.27) -> float:
    """Width in mm of `text` as KiCad draws it at this size (one line)."""
    text = str(text).replace("{slash}", "/")
    while _MARKUP.search(text):
        text = _MARKUP.sub(r"\1", text)
    if not text:
        return 0.0
    return max(0.3, sum(_ADVANCE.get(c, _WIDE) for c in text) + _END) * size_mm


def descends(text: str, size_mm: float = 1.27) -> float:
    """How far below its line this text's ink goes (g, p, y ...): a third of the size, or nothing."""
    return 0.33 * size_mm if DESCENDERS & set(str(text)) else 0.0


PAPER_MM = {"A5": (210, 148), "A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594),
            "A0": (1189, 841), "A": (279.4, 215.9), "B": (431.8, 279.4), "C": (558.8, 431.8),
            "D": (863.6, 558.8), "E": (1117.6, 863.6), "USLetter": (279.4, 215.9), "USLegal": (355.6, 215.9),
            "USLedger": (431.8, 279.4)}
FRAME_MM = 12.0                    # paper edge to the inside of the frame
TITLE_BLOCK_MM = (108.0, 32.0)     # width, height, in the frame's bottom right corner
_PAPER = re.compile(r'\(paper\s+"([^"]+)"(?:\s+([\d.]+)\s+([\d.]+))?(\s+portrait)?\s*\)')


def page(sheet_text: str) -> dict:
    """{"paper", "size": (w, h), "frame": box inside the frame, "title_block": box} of a sheet, boxes
    as (x0, y0, x1, y1) in mm. A sheet with no paper entry is A4, as KiCad reads it."""
    m = _PAPER.search(sheet_text)
    name = m.group(1) if m else "A4"
    if m and name == "User" and m.group(2):
        w, h = float(m.group(2)), float(m.group(3))
    else:
        w, h = PAPER_MM.get(name, PAPER_MM["A4"])
        if m and m.group(4):
            w, h = h, w
    return {"paper": name, "size": (w, h), **frame_and_title(w, h)}


def frame_and_title(w: float, h: float) -> dict:
    frame = (FRAME_MM, FRAME_MM, w - FRAME_MM, h - FRAME_MM)
    return {"frame": frame,
            "title_block": (frame[2] - TITLE_BLOCK_MM[0], frame[3] - TITLE_BLOCK_MM[1], frame[2], frame[3])}
