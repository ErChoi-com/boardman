"""demo_new.py: the drawing check's overlap findings on KiCad demo sheets, split into those the check had before
(old) and the new kinds of element; prints counts and a sample of the new ones."""
import sys, glob, collections, random
sys.path.insert(0, "/repo")
from pathlib import Path
from kicad_mcp import sch_drawing_check as D
NEW = ("on its own body", "of pin ", "no-connect mark", "the note ", "the sheet box", "lies on the pin", "across or along the pin", "along the outline", "Footprint", "Datasheet")
tot = collections.Counter(); sample = []; sheets = 0; err = collections.Counter()
for f in sorted(glob.glob("/s/swarm/cp9/run/d_*/*.kicad_sch")) + sys.argv[1:]:
    try:
        iss = D._sheet(Path(f), 1.27, "left_to_right", 0.75, 0, 38.1)
    except Exception as e:
        err[type(e).__name__] += 1; continue
    sheets += 1
    for i in iss:
        if i["kind"] not in ("text_overlap", "parts_overlap", "wire_through_part", "wire_on_pin", "wires_overlap", "in_title_block", "outside_frame"): continue
        new = next((n for n in NEW if n in i["what"]), None) or (None if " Reference " in i["what"] or " Value " in i["what"] or " label " in i["what"] or i["kind"] in ("parts_overlap", "wire_through_part", "wires_overlap", "in_title_block", "outside_frame") else "other field")
        tot[new or "old kinds"] += 1
        if new: sample.append((new, Path(f).parent.name[2:] + "/" + Path(f).stem, i["what"][:150]))
print(sheets, "sheets", dict(err)); print(dict(tot))
random.Random(1).shuffle(sample)
seen = collections.Counter()
for n, f, w in sample:
    if seen[n] < 4: seen[n] += 1; print(f"[{n}] {f}: {w}")
