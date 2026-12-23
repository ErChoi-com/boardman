"""count.py <root.kicad_sch> ...: the drawing check's findings per rule and kind, crossings counted at 0."""
import sys, json, collections
sys.path.insert(0, sys.argv[1]); code = sys.argv[1]
from pathlib import Path
from kicad_mcp import sch_drawing_check as D, hierarchy as H
from kicad_mcp.drawing_rules import RULE_OF
for root in sys.argv[2:]:
    files = []
    for n in H.tree(H.project_root(root)):
        f = Path(n["file"])
        if f.exists() and f not in files: files.append(f)
    c = collections.Counter(); ex = collections.defaultdict(list)
    for f in files:
        try:
            for i in D._sheet(f, 1.27, "left_to_right", 0.75, 0, 38.1):
                c[i["kind"]] += 1; ex[i["kind"]].append(f.stem[:8] + ": " + i["what"][:110])
        except Exception as e:
            c["ERROR " + type(e).__name__] += 1
    by_rule = collections.Counter()
    for k, v in c.items(): by_rule[RULE_OF[k].name if k in RULE_OF else k] += v
    print(Path(root).parent.name, len(files), "sheets |", dict(by_rule), "|", dict(c))
    if "-v" in sys.argv[0:1] or len(sys.argv) > 20: pass
    for k in ("stands_alone", "wires_overlap"):
        for e in ex[k][:4]: print("    ", k, e)
