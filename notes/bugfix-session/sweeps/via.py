import sys; sys.path.insert(0,'/w'); import pcbnew,collections,re
from pathlib import Path
f=next(Path('/usr/share/kicad/demos').rglob('RoyalBlue54L-Feather.kicad_pcb')); t=f.read_text()
i=t.find('via blind'); print(t[i-3:i+260]); print('drills',collections.Counter(re.findall(r'\(via(?: blind| micro)?\s[^@]*?\(drill ([\d.e-]+)\)',t)).most_common(8))
b=pcbnew.LoadBoard(str(f)); print(collections.Counter((v.GetViaType(),v.GetDrillValue(),v.GetWidth(0)) for v in b.GetTracks() if v.Type()==pcbnew.PCB_VIA_T))
b.Save('/tmp/x.kicad_pcb'); t=open('/tmp/x.kicad_pcb').read(); i=t.find('via blind'); print(t[i-3:i+260])
