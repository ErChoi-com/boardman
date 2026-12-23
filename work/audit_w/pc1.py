exec(open('/w/pc.py').read())
G=Path('/good/gamepad'); P=G/'fab/jlcpcb'
ref=cp.Reference(G,'kicad-cli')
r0=cp.check(P,ref); T=r0['turns']; rep('gamepad as is',r0); rep('gamepad, turns accepted',cp.check(P,ref,turns=T))
# A wrong LCSC in second number column
d=case(P); f,r,c=rows(d,'bom'); i=c['part']
new=[row[:i]+(['MPN'] if k==0 else [''])+[row[i] if k!=1 else 'C9999999']+row[i+1:] for k,row in enumerate(r)]
wr(f,new); print(new[:3]); rep('A: wrong LCSC, empty MPN column before it',cp.check(d,ref,turns=T),['bom'])
d=case(P); f,r,c=rows(d,'bom'); r[1][i]='C9999999'; wr(f,r); rep('A0: same without MPN column',cp.check(d,ref,turns=T),['bom'])
# B schematic footprint changed since, BOM follows schematic, board old
parts,_=ref.schematic
cand=[p.ref for p in parts.values() if p.footprint.endswith('R_0603_1608Metric') and p.ref in ref.positions]; R=sorted(cand)[0]; print('R',R,parts[R].footprint)
pj=board_edit(G,lambda t:fpedit(t,R,lambda b:b.replace('R_0603_1608Metric','R_1206_3216Metric'),'symbol'),'gamepad.kicad_sch')
d=case(P); f,r,c=rows(d,'bom'); row=next(x for x in r if R in re.split('[, ]+',x[c['ref']])); L=[x for x in row[c['ref']].split(',') if x!=R]
if L: row[c['ref']]=','.join(L); r.append(list(row)); r[-1][c['ref']]=R
r[-1 if L else r.index(row)][c['footprint']]='R_1206_3216Metric'; wr(f,r)
rep('B: schematic/BOM say 1206, board has 0603 '+R,cp.check(d,pj,cli='kicad-cli',turns=T))
# B2 value: board value differs
# C board dnp, schematic not
def dn(b):
    return re.sub(r'\(attr smd\)','(attr smd dnp)',b,count=1)
pj=board_edit(G,lambda t:fpedit(t,R,dn)); d=case(P); f,r,c=rows(d,'positions'); wr(f,[x for x in r if x[c['ref']]!=R]); rep('C: board marks '+R+' DNP, schematic fits it; in BOM, not in positions',cp.check(d,pj,cli='kicad-cli',turns=T)); 
rr=cp.check(d,pj,cli='kicad-cli',turns=T); rep('C detail',rr,['positions','bom'])
# D single pin
cnt={}
for q in ref.board.pads: cnt.setdefault(q.ref,set()).add(q.pin)
print('D one-pin parts:',[(p.ref,p.value,{k:v for k,v in p.fields.items() if 'LCSC' in k}) for p in parts.values() if p.ref in cnt and len(cnt[p.ref]-{''})<2])
# F one diode flipped to the bottom, KiCad's own exports, turned 180
import pcbnew
pj=board_edit(G,lambda t:t+'\n'); b=pcbnew.LoadBoard(str(pj/'gamepad.kicad_pcb')); fp=next(x for x in b.GetFootprints() if x.GetReference().startswith('D') and 'D_SOD' in x.GetFPID().GetUniStringLibItemName()); D=fp.GetReference(); fp.Flip(fp.GetPosition(),pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
for ang in (0,90):
    fp.SetOrientationDegrees(ang); pcbnew.SaveBoard(str(pj/'gamepad.kicad_pcb'),b); r2=cp.Reference(pj,'kicad-cli'); w=r2.positions[D]; print(D,w)
    d=case(P); f,r,c=rows(d,'positions')
    for x in r[1:]:
        q=r2.positions.get(x[c['ref']])
        if q: x[c['rot']]=str(float(q['Rot'])); x[c['side']]=q['Side']; x[c['x']]=q['PosX']; x[c['y']]=q['PosY']
    wr(f,r); rep(f'F0: {D} bottom at {ang}, right',cp.check(d,r2),['turns','positions'])
    x=next(x for x in r if x[c['ref']]==D); x[c['rot']]=str((float(x[c['rot']])+180)%360); wr(f,r)
    rep(f'F: {D} bottom at {ang}, turned round, no list',cp.check(d,r2),['turns']); rep(f'F: same, list says 0',cp.check(d,r2,turns={'D_SOD-123':0}),['turns'])
