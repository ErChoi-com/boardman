import sys,re; sys.path.insert(0,'/n/fzb')
import pcbnew
from kicad_mcp import edge_check as X
from kicad_mcp.app import FOOTPRINT_DIR
for lib in X.EDGE_LIBS:
    d=str(FOOTPRINT_DIR/f'{lib}.pretty'); u=[];v=tot=0
    for f in sorted((FOOTPRINT_DIR/f'{lib}.pretty').glob('*.kicad_mod')):
        fp=pcbnew.FootprintLoad(d,f.stem); fp.SetFPID(pcbnew.LIB_ID(lib,f.stem)); tot+=1
        if X._mouth(fp) is None:
            if 'vertical' in f.stem.lower(): v+=1
            else: u.append(f.stem+' | '+fp.GetLibDescription()[:110])
    print('##',lib,tot,'vertical',v,'unknown',len(u)); print('\n'.join(u))
