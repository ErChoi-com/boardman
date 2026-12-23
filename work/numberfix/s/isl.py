import sys; sys.path[:0]=['.','tests']
import test_layout_checks as T, tempfile, pathlib, pcbnew, re
def plant(b):
    T.TB._track(b, "SIG", pcbnew.F_Cu, [(106.0, 121.5), (131.0, 121.5)], 2.9)
    for s in (-1, 1): T._strip(b, "GND", 121.5 + s * 1.65, 121.5 + s * 2.65)
p=T._pads_free(pathlib.Path(tempfile.mkdtemp()),'a',plant)
print(re.findall(r'\(island[^)]*\)',open(p).read()))
b=pcbnew.LoadBoard(p)
for z in b.Zones():
    for l in z.GetLayerSet().CuStack(): print(z.GetNetname(),l,z.IsIsland(l,0), z.GetFilledPolysList(l).OutlineCount())
q=z.GetFilledPolysList(l)
for x in ('UnitSet','Collide','Outline'): print(x,hasattr(q,x), hasattr(q.Outline(0),x))
pad=list(b.GetPads())[0]
try: print(q.Collide(pad.GetEffectiveShape(l),1000))
except Exception as e: print(e)
print(q.Outline(0).PointInside(pad.GetPosition()))
