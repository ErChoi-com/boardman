"""bitpage.py <manual .txt> NAME...: the printed page(s) of each "Bit(s) n NAME" register-bit description. Read-only; run with python3 -I."""
import re, sys
pages = open(sys.argv[1], encoding="utf-8", errors="replace").read().split("\f")
def num(pg, i):
    m = re.search(r"\b(\d{1,4})/\d{3,4}\b", pg[-600:]) or re.search(r"\b(\d{1,4})/\d{3,4}\b", pg[:600])
    return int(m.group(1)) if m else i + 1
for name in sys.argv[2:]:
    hits = [num(pg, i) for i, pg in enumerate(pages) if re.search(rf"Bits? [\d:]+ {name}(\[|:|\s)", pg)]
    print(name, hits[:6])
