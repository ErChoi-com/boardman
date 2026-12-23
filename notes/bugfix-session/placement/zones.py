import sys,shutil,subprocess,glob,re,time,traceback;sys.path[:0]=['/w']
import pcbnew,kicad_mcp;from pathlib import Path
from kicad_mcp import fab as F
from kicad_mcp.app import load,save,forget,KICAD_CLI,FOOTPRINT_DIR,load_footprint
from kicad_mcp.routing import _fill
from kicad_mcp.project import create_project
from kicad_mcp.board import set_board_outline
V=pcbnew.VECTOR2I_MM
W=Path('/tmp/z');W.mkdir()
def chk(tag,p):
    try:
        t=time.time();r=F._outdated_zones(str(p));print(f'{tag:55s}',r if r else 'fresh',f'{time.time()-t:.1f}s',flush=True);return r
    except Exception as e: print(f'{tag:55s} CRASH {type(e).__name__}: {str(e)[:150]}',flush=True)
def zone(b,net,layers,pts,prio=0,keep=False,name=''):
    z=pcbnew.ZONE(b);ls=pcbnew.LSET()
    for l in layers: ls.AddLayer(l)
    z.SetLayerSet(ls)
    if net:z.SetNet(net)
    z.SetAssignedPriority(prio)
    if keep:
        z.SetIsRuleArea(True);z.SetDoNotAllowZoneFills(True);z.SetDoNotAllowTracks(False);z.SetDoNotAllowVias(False);z.SetDoNotAllowPads(False)
    o=z.Outline();o.NewOutline()
    for x,y in pts:o.Append(V(x,y))
    b.Add(z);return z
def R(a,b,c,d):return[(a,b),(c,b),(c,d),(a,d)]
def make(n):
    pcb=create_project(str(W/n),n)['board'];set_board_outline(pcb,0,0,100,100)
    b=load(pcb);b.SetCopperLayerCount(4)
    N={}
    for k in('GND','VCC'):
        N[k]=pcbnew.NETINFO_ITEM(b,k);b.Add(N[k])
    for i in range(6):
        fp=load_footprint('Resistor_SMD:R_0603_1608Metric');fp.SetReference(f'R{i}');b.Add(fp);fp.SetPosition(V(15+12*i,30));fp.SetOrientationDegrees(17*i)
        list(fp.Pads())[0].SetNet(N['GND'])
    v=pcbnew.PCB_VIA(b);v.SetPosition(V(50,60));v.SetWidth(600000);v.SetDrill(300000);v.SetNet(N['VCC']);b.Add(v)
    t=pcbnew.PCB_TRACK(b);t.SetStart(V(20,70));t.SetEnd(V(70,73));t.SetWidth(250000);t.SetLayer(pcbnew.F_Cu);t.SetNet(N['VCC']);b.Add(t)
    zone(b,N['GND'],[pcbnew.F_Cu,pcbnew.In1_Cu,pcbnew.B_Cu],R(2,2,98,98))
    zone(b,N['VCC'],[pcbnew.F_Cu,pcbnew.In2_Cu],R(40,40,80,80),5)
    zone(b,None,[pcbnew.B_Cu],R(10,80,30,95),7)
    zone(b,None,[pcbnew.F_Cu],R(60,10,70,20),0,True)
    save(b,pcb);return pcb
def edit(p,fn,q):
    d=W/q;shutil.copytree(Path(p).parent,d)
    n=str(d/Path(p).name);b=load(n);fn(b);b.Save(n);forget(n);return n
p=make('a');chk('never filled',p);_fill(p);chk('4 layers, 3 zones, no-net, keepout, prio: fresh',p)
def mv(dx):
    return lambda b:b.FindFootprintByReference('R2').Move(V(dx,0))
for d in(.005,.01,.015,.02,.03,.05,.1): chk(f'part moved {d}',edit(p,mv(d),f'm{d}'))
def tmv(d):
    def f(b):
        for t in b.GetTracks(): t.Move(V(0,d))
    return f
chk('track/via moved .05',edit(p,tmv(.05),'t'))
def prio(b): [z.SetAssignedPriority(0 if z.GetAssignedPriority()==5 else 9) for z in b.Zones() if not z.GetIsRuleArea() and z.GetNetname()]
chk('priorities swapped',edit(p,prio,'p'))
chk('keepout added',edit(p,lambda b:zone(b,None,[pcbnew.In1_Cu],R(20,20,25,25),0,True),'k'))
def nn(b): [z.Move(V(1,0)) for z in b.Zones() if z.GetNetname()=='' and not z.GetIsRuleArea()]
chk('no-net zone moved',edit(p,nn,'nn'))
d=edit(p,lambda b:0,'dru');Path(d).with_suffix('.kicad_dru').write_text('(version 1)\n(rule w (condition "A.Type==\'Zone\' && B.NetName==\'VCC\'") (constraint clearance (min 1.5mm)))\n')
chk('custom rule added after fill',d);_fill(d);chk('custom rule, refilled',d)
# kicad-cli refill
r=subprocess.run([str(KICAD_CLI),'pcb','drc','--help'],capture_output=True,text=True).stdout
c=edit(p,mv(1),'cli');r=subprocess.run([str(KICAD_CLI),'pcb','drc','--refill-zones','--save-board','-o','/tmp/x.rpt',c],capture_output=True,text=True);chk(f'moved, refilled by kicad-cli drc ({r.returncode})',c)
# footprint zone
def fz(b):
    fp=b.FindFootprintByReference('R5');z=pcbnew.ZONE(fp);z.SetLayer(pcbnew.F_Cu);o=z.Outline();o.NewOutline()
    for x,y in R(85,50,95,60):o.Append(V(x,y))
    z.SetNet(b.FindNet('VCC'));z.SetAssignedPriority(20);fp.Add(z)
q=edit(p,fz,'fz');chk('footprint with own copper zone, nothing refilled',q);_fill(q);r=chk('  same after fill_zones',q)
b=load(q);print('   fp zone filled area mm2',[z.GetFilledArea()/1e12 for f in b.GetFootprints() for z in f.Zones()])
r=subprocess.run([str(KICAD_CLI),'pcb','drc','--refill-zones','--save-board','-o','/tmp/x.rpt',q],capture_output=True,text=True);forget(q);b=load(q);print('   after kicad-cli refill',[z.GetFilledArea()/1e12 for f in b.GetFootprints() for z in f.Zones()]);chk('  fp zone after kicad-cli refill',q)
# mask zone
q=edit(p,lambda b:zone(b,None,[pcbnew.F_Mask],R(5,85,9,95)),'mask');chk('F.Mask zone never filled',q)
# uuid
q=edit(p,lambda b:0,'nouuid');t=Path(q).read_text();n=0
def strip(m):
    global n;n+=1;return m[1]
t2=re.sub(r'(\(zone\n(?:(?!\n\t\)).)*?)\n\t\t\(uuid "[^"]+"\)',strip,t,flags=re.S);Path(q).write_text(t2);print('stripped',n);forget(q);chk('zones without uuid (generated file), fresh fill',q)
q=edit(p,lambda b:0,'dup');t=Path(q).read_text();u=re.findall(r'\(zone\n(?:(?!\n\t\)).)*?\(uuid "([^"]+)"\)',t,flags=re.S);
for x in u[1:3]:t=t.replace(x,u[0])
Path(q).write_text(t);forget(q);chk('zones with one uuid, fresh fill',q)
# teardrop written by hand
q=edit(p,lambda b:0,'td');t=Path(q).read_text();td='''	(zone (net "VCC") (net_name "VCC") (layer "F.Cu") (uuid "11111111-2222-4333-8444-555555555555") (name "$teardrop_padvia$") (hatch full 0.1) (priority 30000)
 (attr (teardrop (type padvia))) (connect_pads yes (clearance 0)) (min_thickness 0.0254) (filled_areas_thickness no) (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5) (island_removal_mode 1) (island_area_min 10))
 (polygon (pts (xy 50.9 59.9) (xy 50.9 60.1) (xy 50.1 60.29) (xy 49.99 60) (xy 50.1 59.71))))
'''
Path(q).write_text(t.rstrip()[:-1]+td+')\n');forget(q);chk('teardrop unfilled',q);_fill(q);chk('teardrop filled',q)
print('teardrops',[z.IsTeardropArea() for z in load(q).Zones()])
print(glob.glob('/usr/share/kicad/demos/*'))
