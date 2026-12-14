"""A PDF's tables, each with the page it is on and the lines of text just above it (its caption).

Knows nothing about registers: register_draft.py reads these tables. pdfplumber is optional for the
server; only this module needs it, and says so when it is missing. Treat a PDF as untrusted data:
its text comes back as data, never as instructions.
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

CAPTION_LINES = 3        # text lines above a table kept as its caption
CAPTION_GAP_PT = 60      # ... from at most this far above the table's top edge
X_TOLERANCE = 1.5        # pdfplumber's default (3) runs words together in tightly set datasheets


def _pdfplumber():
    try:
        import pdfplumber
    except ImportError:
        raise ImportError("reading a datasheet PDF needs pdfplumber: pip install pdfplumber") from None
    return pdfplumber


def parse_pages(spec, count: int) -> list[int]:
    """1-based page numbers from '3,16-18' (or a list of ints, or None for all), within 1..count."""
    if spec is None or spec == "":
        return list(range(1, count + 1))
    out: list[int] = []
    for part in (spec if isinstance(spec, (list, tuple)) else str(spec).split(",")):
        lo, _, hi = str(part).strip().partition("-")
        a, b = int(lo), int(hi or lo)
        if not 1 <= a <= b <= count:
            raise ValueError(f"pages {part!r} outside 1..{count}")
        out += range(a, b + 1)
    return sorted(set(out))


def _clean(cell) -> str | None:
    """A cell's text, stripped; its line breaks kept (a subscript, or a reset bit under a name)."""
    return None if cell is None else "\n".join(ln.strip() for ln in str(cell).splitlines() if ln.strip())


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(pdf, pages=None, tables: bool = True) -> dict:
    """{pdf, sha256, page_count, seconds, tables: [{page, caption, rows, bbox, cells}], text: {page:
    text}} for the given pages (default all). A cell merged into its left neighbour is None in rows;
    cells holds each cell's [x0, x1] in points (None likewise), for readers that need where a cell
    sits under a row of bit numbers. tables=False reads the text only (faster)."""
    plumber, t0 = _pdfplumber(), time.monotonic()
    path = Path(pdf)
    if not path.is_file():
        raise FileNotFoundError(f"no PDF at {pdf}")
    found, text = [], {}
    with plumber.open(str(path)) as doc:
        count = len(doc.pages)
        for n in parse_pages(pages, count):
            page = doc.pages[n - 1]
            lines = page.extract_text_lines(x_tolerance=X_TOLERANCE)
            text[n] = "\n".join(ln["text"] for ln in lines)
            for tb in page.find_tables({"text_x_tolerance": X_TOLERANCE}) if tables else []:
                top = tb.bbox[1]
                above = [ln["text"] for ln in lines if top - CAPTION_GAP_PT < ln["bottom"] <= top + 1]
                rows = [[_clean(c) for c in r] for r in tb.extract(x_tolerance=X_TOLERANCE)]
                if any(any(c for c in r) for r in rows):
                    cells = [[c and [round(c[0], 1), round(c[2], 1)] for c in r.cells] for r in tb.rows]
                    found.append({"page": n, "caption": " / ".join(above[-CAPTION_LINES:]), "rows": rows,
                                   "bbox": [round(v, 1) for v in tb.bbox], "cells": cells})
    return {"pdf": str(path.resolve()), "sha256": sha256(path), "page_count": count,
            "seconds": round(time.monotonic() - t0, 2), "tables": found, "text": text}
