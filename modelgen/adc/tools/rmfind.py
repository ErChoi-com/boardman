"""rmfind.py <manual .txt> <regex> [context lines]: each line that matches, with the printed page number
(from the 'NNN/MMMM' page footer) and the lines around it. Read-only; run with python3 -I."""
import re
import sys

t = open(sys.argv[1], encoding="utf-8", errors="replace").read()
ctx = int(sys.argv[3]) if len(sys.argv) > 3 else 2
pat = re.compile(sys.argv[2], re.I)
for i, pg in enumerate(t.split("\f")):
    m = re.search(r"\b(\d+)/(\d{3,4})\b", pg[-600:]) or re.search(r"\b(\d+)/(\d{3,4})\b", pg[:600])
    num = m.group(1) if m else f"pdf{i + 1}"
    lines = pg.splitlines()
    for j, ln in enumerate(lines):
        if pat.search(ln):
            print(f"--- p.{num}")
            print("\n".join(x.rstrip() for x in lines[max(0, j - ctx):j + ctx + 1]))
