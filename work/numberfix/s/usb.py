import sys
from kicad_mcp.design_check import _Board, load_intent
from kicad_mcp.renode_parts import _alternates
import glob,shutil,tempfile,os
from pathlib import Path
import test_board_e2e as E
for src in ("/repo/examples/gamepad-two-stick/board/gamepad.kicad_sch","/repo/examples/NodeX-F407/NodeX-F407/NodeX-F407.kicad_sch","E2E"):
    if src=="E2E":
        os.chdir(tempfile.mkdtemp()); s=E._project()["sch"]
    else:
        d=Path(tempfile.mkdtemp())/"p"; shutil.copytree(Path(src).parent,d); s=str(d/Path(src).name)
    b=_Board(str(s),load_intent(None,str(s)))
    print("=====",src)
    for r,i in b.parts.items():
        t=(i["lib"]+i["value"]+i["footprint"]).upper()
        if "USB" in t: print(r,i["lib"],i["value"],{p:(d["name"],d["net"]) for p,d in i["pins"].items()})
    for n,ps in b.nets.items():
        if any(k in n.upper() for k in ("USB","CC","SDA","SCL","D+","D-")) and not n.startswith("unconnected"):
            print("  net",n,[(r,p,b.parts[r]["pins"][p]["name"],b.parts[r]["value"]) for r,p in ps])
