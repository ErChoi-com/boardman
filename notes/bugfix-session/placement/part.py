import sys,re;sys.path[:0]=['/w','/s/aud_fab']
import pcbnew,kicad_mcp;from pathlib import Path
exec(open('/s/aud_fab/zones.py').read().split("p=make('a')")[0])
# two overlapping areas of one net, one of them old
pcb=make('ov');b=load(pcb);z=zone(b,b.FindNet('GND'),[pcbnew.F_Cu],R(10,10,60,38),3);save(b,pcb);_fill(pcb);chk('overlapping same net, fresh',pcb)
def far(b): b.FindFootprintByReference('R3').Move(V(0,-6))
chk('overlapping same net, part moved',edit(pcb,far,'ov2'))
def one(b):
    z=[z for z in b.Zones() if z.GetAssignedPriority()==3][0];z.UnFill()
chk('overlapping same net, one area unfilled',edit(pcb,one,'ov3'))
def netsw(b): [z.SetNet(b.FindNet('VCC')) for z in b.Zones() if z.GetAssignedPriority()==3]
chk('area given another net, not refilled',edit(pcb,netsw,'ov4'))
chk('unfilled mask area',edit(pcb,lambda b:zone(b,None,[pcbnew.F_Mask],R(5,85,9,95)),'mk'))
# rule offset with a rotation field
import json,csv
pcb=create_project('/tmp/rf/r','r')['board'];set_board_outline(pcb,0,0,60,60);b=load(pcb)
for i,f in enumerate(({},{'JLC Rotation Offset':'0'},{'JLC Position Offset':'0, 0'},{'JLC Rotation Offset':'nan'},{'JLC Position Offset':'1,5; 2,0'})):
    fp=load_footprint('Package_TO_SOT_SMD:SOT-23');fp.SetReference(f'Q{i}');b.Add(fp);fp.SetPosition(V(10+8*i,20))
    for k,v in f.items():fp.SetField(k,v)
save(b,pcb);(Path(pcb).parent/'jlc_rotations.json').write_text('{"rules":[{"pattern":"^SOT-23$","rotation":180,"offset":[1,0]}]}')
r=getattr(F.fab_package,'fn',F.fab_package)(pcb,waive=['all']);print(open(r['cpl']).read());print(open(Path(r['dir'])/'PLACEMENT.txt').read().split('\n\n')[1])
