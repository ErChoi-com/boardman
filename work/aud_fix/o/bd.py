import sys,shutil
from pathlib import Path
sys.path.insert(0,'/fix'); sys.path.insert(0,'/o')
import kicad_mcp,pcbnew
from val import good_board
src=good_board(Path('/tmp/src'))
names={'plain':'t','spaces':'my board v2','dots':'ctl.v1.2','dash':'a-JLCPCB-b','uni':'плата-é板','regex':'x(1)+[z]$','pct':'100% #1','lead':'.hid'}
for k,n in names.items():
    d=Path('/tmp/boards')/k; d.mkdir(parents=True)
    for e in('.kicad_pcb','.kicad_pro','.kicad_sch'): shutil.copy(src.with_suffix(e),d/(n+e))
d=Path('/tmp/boards/four'); d.mkdir(); b=pcbnew.LoadBoard(str(src)); b.SetCopperLayerCount(6); b.SetLayerName(pcbnew.In1_Cu,'GND plane.1'); pcbnew.SaveBoard(str(d/'four.kicad_pcb'),b)
