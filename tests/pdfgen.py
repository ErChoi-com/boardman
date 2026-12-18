"""A tiny PDF writer for tests: text lines and ruled tables on letter pages, standard library only.

Enough of PDF for pdfplumber to find the tables by their rules and read the text, so the datasheet
reader is tested end to end without shipping a vendor's datasheet. A cell given as None is merged
into the cell on its left (no rule between them), as datasheet tables merge header and field cells.
"""
from __future__ import annotations

PAGE_W, PAGE_H = 612, 792
FONT_PT = 8
LINE_PT = 9           # line pitch inside a cell
PAD_PT = 2


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _text(x: float, y: float, s: str) -> str:
    return f"BT /F1 {FONT_PT} Tf {x:.1f} {y:.1f} Td ({_esc(s)}) Tj ET\n"


def _line(x0, y0, x1, y1) -> str:
    return f"{x0:.1f} {y0:.1f} m {x1:.1f} {y1:.1f} l S\n"


def table(x: float, top: float, widths: list[float], rows: list[list], row_h: float = 20) -> str:
    """Content stream of a ruled table: its top-left corner at (x, top) from the page's top."""
    out, y = [], PAGE_H - top
    xs = [x]
    for w in widths:
        xs.append(xs[-1] + w)
    out.append(_line(xs[0], y, xs[-1], y))
    for row in rows:
        yb = y - row_h
        out.append(_line(xs[0], yb, xs[-1], yb))
        out.append(_line(xs[0], y, xs[0], yb) + _line(xs[-1], y, xs[-1], yb))
        for i, cell in enumerate(row):
            if i and cell is not None:
                out.append(_line(xs[i], y, xs[i], yb))
            for k, ln in enumerate(str(cell or "").split("\n")):
                out.append(_text(xs[i] + PAD_PT, y - PAD_PT - FONT_PT - k * LINE_PT, ln))
        y = yb
    return "".join(out)


def text(x: float, top: float, lines: list[str]) -> str:
    """Content stream of text lines from (x, top), top measured from the page's top."""
    return "".join(_text(x, PAGE_H - top - FONT_PT - k * LINE_PT * 1.5, ln) for k, ln in enumerate(lines))


def write(path, pages: list[str]) -> None:
    """A PDF of pages, each a content stream built from text() and table()."""
    n = len(pages)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(f"{3 + 2 * i} 0 R" for i in range(n)), n)]
    font = 3 + 2 * n
    for i, content in enumerate(pages):
        data = content.encode("latin-1")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] /Contents {4 + 2 * i} 0 R "
                    f"/Resources << /Font << /F1 {font} 0 R >> >> >>")
        objs.append(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for k, o in enumerate(objs, 1):
        offsets.append(len(out))
        body = o if isinstance(o, bytes) else o.encode("latin-1")
        out += b"%d 0 obj\n" % k + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    with open(path, "wb") as f:
        f.write(bytes(out))
