import sys; sys.path.insert(0,'/w'); import pcbnew
b=pcbnew.BOARD(); fp=pcbnew.FOOTPRINT(b); p=pcbnew.PAD(fp); z=pcbnew.ZONE(b)
for o in (p,fp,z):
    print(type(o).__name__,[m for m in dir(o) if 'learance' in m])
    try:
        o.SetLocalClearance(5); print(o.GetLocalClearance()); o.SetLocalClearance(None); print('after None',o.GetLocalClearance())
    except Exception as e: print('ERR',str(e)[:200])
