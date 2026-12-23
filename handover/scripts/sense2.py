"""As sense.py, also printing auto_layout_schematic's own report. sense2.py <tag> [netlist path]"""
import sys, json, shutil
from pathlib import Path
import os
sys.path.insert(0, os.environ.get("CODE", "/repo"))
import kicad_mcp
from kicad_mcp import sch_autoplace as A
from kicad_mcp.netlist_design import design_from_netlist
from kicad_mcp.style import set_schematic_style
from kicad_mcp.design_check import check_board, _SECTIONS
if os.environ.get('NVAR'): A.VARIANTS = tuple(A.VARIANTS[int(i)] for i in os.environ['NVAR'].split(','))
orig = A.auto_layout_schematic
def spy(*a, **k):
    r = orig(*a, **k)
    print("LAYOUT", json.dumps({k: v for k, v in r.items() if k in ("wired", "labelled", "paper", "variant", "tried")}))
    return r
A.auto_layout_schematic = spy
tag = sys.argv[1]
net = sys.argv[2] if len(sys.argv) > 2 else "/repo/tests/testdata/e2e_board/board.net"
d = Path("/s/work") / tag
shutil.rmtree(d, ignore_errors=True)
r = design_from_netlist(str(d), "sensenode", Path(net).read_text())
sch = str(d / "sensenode.kicad_sch")
set_schematic_style(sch, {"max_crossings": 0})
c = check_board(sch, skip=[n for n in _SECTIONS if n != "drawing"])
print(json.dumps(c["sections"]["drawing"], indent=1)[:6000])
print("ERC", r.get("erc"))
