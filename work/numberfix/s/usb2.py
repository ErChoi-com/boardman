import glob,shutil,tempfile,os,sys
from pathlib import Path
from kicad_mcp.design_check import check_design
import test_board_e2e as E
for src in ("/repo/examples/gamepad-two-stick/board/gamepad.kicad_sch","/repo/examples/NodeX-F407/NodeX-F407/NodeX-F407.kicad_sch","E2E"):
    if src=="E2E":
        os.chdir(tempfile.mkdtemp()); s=E._project()["sch"]
    else:
        d=Path(tempfile.mkdtemp())/"p"; shutil.copytree(Path(src).parent,d); s=str(d/Path(src).name)
    r=check_design(str(s)); print("=====",src,r["status"])
    for f in r["findings"]:
        if f["check"][:3] in("usb","i2c") or not f["ok"]: print("  ",f["ok"],f["check"],f["part"],f["value"],f["formula"])
    for n in r["needs"]: print("  need",n)
