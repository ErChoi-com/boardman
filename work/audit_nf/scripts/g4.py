s=open('/a/scripts/f1.py').read(); exec(s[:s.index("for r in(\"100\"")])
only={"J1":H,"R1":"10","R2":"10k","C1":"10u 10V"}
# IN fed only from the connector: R1 series, C1 behind it sees 12 V
import kicad_mcp.design_check as D
def full(name,parts,nets,x):
    n[0]+=1; s=V.schematic(W/str(n[0]),parts,nets); r=D.check_board(s,x,skip=[k for k in D._SECTIONS if k not in('voltages','stress')])
    print('##',name,{k:v for k,v in r.items() if k!='sections'}); [print('   ',k,v) for k,v in r['sections'].items() if k in('voltages','stress')]
    c=check_stress(s,x); print('    check_stress',c['status'],c.get('why'),[(q['part'],q.get('gap'),q['power_path']) for q in c['needs']])
def pair(cv,rng):
    return U({"J1":H,"J2":H,"R1":"10k","R2":"10k","C1":cv},{"A":["J1.1","R1.1","C1.1"],"B":["J2.1","R2.1","C1.2"],"GND":["J1.2","J2.2","R1.2","R2.2"]},{"A":rng,"B":rng})
full('cap 16V across A,B -5..5',*pair("1u 16V",[-5,5]))
full('cap 9V across A,B -5..5',*pair("1u 9V",[-5,5]))
full('100R 0603 across A,B 0..3.3',*U({"J1":H,"J2":H,"R1":"10k","R2":"10k","R3":("Device:R","100",F)},{"A":["J1.1","R1.1","R3.1"],"B":["J2.1","R2.1","R3.2"],"GND":["J1.2","J2.2","R1.2","R2.2"]},{"A":[0,3.3],"B":[0,3.3]}))
full('polar A,B 0..5',*U({"J1":H,"J2":H,"R1":"10k","R2":"10k","C1":("Device:C_Polarized","10u 25V")},{"A":["J1.1","R1.1","C1.1"],"B":["J2.1","R2.1","C1.2"],"GND":["J1.2","J2.2","R1.2","R2.2"]},{"A":[0,5],"B":[0,5]}))
full('cap 25V',*pair("1u 25V",[-5,5]))
w=pair("1u 16V",[-5,5]); full('cap 16V waived',w[0],w[1],{**w[2],"parts":{"C1":{"waive":"same signal"}}})
