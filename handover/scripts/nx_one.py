"""nx_one.py <tag> <code> <sheet,...>: NodeX build with only these sheets laid out; findings per sheet."""
import sys, os, shutil, json, importlib.util, time
tag, code, only = sys.argv[1], sys.argv[2], sys.argv[3].split(",")
sys.path.insert(0, code)
d = f"/s/work/nx1_{tag}/ex/NodeX-F407"; shutil.rmtree(f"/s/work/nx1_{tag}", ignore_errors=True); os.makedirs(d)
shutil.copy(f"{code}/examples/NodeX-F407/build.py", d); os.chdir(d)
from kicad_mcp import sch_autoplace as A
orig = A.auto_layout_schematic
def some(path, *a, **k):
    if os.path.basename(path).split(".")[0] not in only: return {}
    t = time.time(); r = orig(path, *a, **k)
    print(os.path.basename(path), r.get("variant"), [(x["variant"], x["cost"], x["findings"]) for x in r.get("tried", [])], round(time.time() - t), "s", flush=True)
    return r
A.auto_layout_schematic = some
spec = importlib.util.spec_from_file_location("nxb", d + "/build.py"); b = importlib.util.module_from_spec(spec)
sys.path.insert(0, code); spec.loader.exec_module(b)
try: b.build()
except Exception as e: print("build:", type(e).__name__, str(e)[:200])
import collections
from pathlib import Path
from kicad_mcp import sch_drawing_check as D
for s in only:
    c = collections.Counter()
    for i in D._sheet(Path(d) / "NodeX-F407" / f"{s}.kicad_sch", 1.27, "left_to_right", 0.75, 0, 38.1):
        c[i["kind"]] += 1
        if i["kind"] in ("text_overlap", "stands_alone", "in_title_block", "outside_frame", "floating_cap"): print("   ", s, i["kind"], i["what"][:140])
    print(s, sum(c.values()), dict(c))
