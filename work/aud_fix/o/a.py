import sys,json,shutil,re,traceback
from pathlib import Path
sys.path.insert(0,sys.argv[1]); sys.path.insert(0,'/o')
import kicad_mcp
from val import schematic,HEADER2
from kicad_mcp import stress as ST, design_check as D
W=Path('/tmp/a'); shutil.rmtree(W,ignore_errors=True)
F=("Device:Fuse","1A"); B=("Device:FerriteBead","600R")
L=("Device:LED","RED"); R=lambda v:("Device:R",v,"Resistor_SMD:R_1206_3216Metric")
def flag(sch,ref,a,b='yes'):
    p=Path(sch);t=p.read_text();at=t.index(f'"Reference" "{ref}"');h=t.rindex(f'({a} ',0,at);e=t.index(')',h);p.write_text(t[:h]+f'({a} {b})'+t[e+1:])
def go(name,parts,nets,it,flags=()):
    try:
        s=schematic(W/name,parts,nets)
        for f in flags: flag(s,*f)
        r=ST.check_stress(s,it); dc=r['dc_currents']
        print(f"## {name}: passed={r['passed']} cur={dc['currents']} kcl={dc['checks']['kcl']['status']} {dc['checks']['kcl'].get('why','')}\n    dio={dc['checks']['diode_forward']} pw={dc['checks']['part_power']}\n    bad={[(f['check'],f['part'],f['value'],f['limit']) for f in r['findings'] if not f['ok']]} needs={[(n['check'],n['part'],n['why'][:90]) for n in r['needs']][:5]}",flush=True)
        c=D.check_board(s,it); print('    CB',c['status'],{k:(v['status'],v['failures'][:4],v.get('why'), [w for w in v['warnings'] if 'diode' in w or 'part_power' in w][:3]) for k,v in c['sections'].items() if k in('stress','design')})
    except Exception as e: print(f'## {name} EXC {type(e).__name__}: {e}'); traceback.print_exc(limit=-3,file=sys.stdout)
it=lambda ref='D1',m='5mA',**k:{"loads":{"+5V":0.03},"parts":{r:{"if_max":m} for r in ref.split()},**k}
base={"R1":R("330"),"D1":L,"J1":HEADER2}
go('3fuses',{**base,"F1":F,"F2":F,"F3":F},{"+5V":["J1.1","F1.1"],"A1":["F1.2","F2.1"],"A2":["F2.2","F3.1"],"VF":["F3.2","R1.1"],"A":["R1.2","D1.2"],"GND":["D1.1","J1.2"]},it())
go('fuse_4leds',{"J1":HEADER2,"F1":F,**{f"R{i}":R("330") for i in range(1,5)},**{f"D{i}":L for i in range(1,5)}},
  {"+5V":["J1.1","F1.1"],"VF":["F1.2"]+[f"R{i}.1" for i in range(1,5)],**{f"A{i}":[f"R{i}.2",f"D{i}.2"] for i in range(1,5)},"GND":["J1.2"]+[f"D{i}.1" for i in range(1,5)]},it("D1 D2 D3 D4","20mA"))
go('fuse_tiny_and_big',{"J1":HEADER2,"F1":F,"R1":R("1Meg"),"D1":L,"R2":R("5")},{"+5V":["J1.1","F1.1"],"VF":["F1.2","R1.1","R2.1"],"A":["R1.2","D1.2"],"GND":["J1.2","D1.1","R2.2"]},it())
go('fuse_led_low',{**base,"F1":F},{"+5V":["J1.1","R1.1"],"A":["R1.2","D1.2"],"K":["D1.1","F1.1"],"GND":["F1.2","J1.2"]},it())
go('fuse_direct_led',{"D1":L,"R1":R("330"),"J1":HEADER2,"F1":F},{"+5V":["J1.1","R1.1"],"A":["R1.2","F1.1"],"B":["F1.2","D1.2"],"GND":["D1.1","J1.2"]},it())
go('bead_two_rails',{**base,"FB1":B},{"+5V":["J1.1","FB1.1"],"+5VA":["FB1.2","R1.1"],"A":["R1.2","D1.2"],"GND":["D1.1","J1.2"]},it())
go('fuse_12_5',{**base,"F1":F},{"+12V":["J1.1","F1.1"],"+5V":["F1.2","R1.1"],"A":["R1.2","D1.2"],"GND":["D1.1","J1.2"]},it())
go('led_to_rail',{**base,"F1":F,"J2":HEADER2},{"+12V":["J1.1","F1.1"],"VF":["F1.2","R1.1"],"A":["R1.2","D1.2"],"+5V":["D1.1","J2.1"],"GND":["J1.2","J2.2"]},it())
N={"+5V":["J1.1","F1.1"],"VF":["F1.2","R1.1"],"A":["R1.2","D1.2"],"GND":["D1.1","J1.2"]}
go('dnp_fuse',{**base,"F1":F},N,it(),[("F1","dnp")])
go('dnp_R',{**base,"F1":F},N,it(),[("R1","dnp")])
go('dnp_R_par',{**base,"F1":F,"R2":R("100")},{**N,"VF":["F1.2","R1.1","R2.1"],"A":["R1.2","R2.2","D1.2"]},it(m='12mA'),[("R2","dnp")])
go('dnp_named_in_intent',{**base,"F1":F},N,it(),[("D1","dnp")])
go('exclude_board',{**base,"F1":F},N,it(),[("D1","on_board","no")])
go('exclude_bom',{**base,"F1":F},N,it(),[("D1","in_bom","no")])
go('exclude_sim_fuse',{**base,"F1":F},N,it(),[("F1","exclude_from_sim")])
go('conn_on_anode',{**base,"J3":("Connector:TestPoint","TP")},{"+5V":["J1.1","R1.1"],"A":["R1.2","D1.2","J3.1"],"GND":["D1.1","J1.2"]},it())
go('conn_hdr_on_anode',{**base,"J3":HEADER2},{"+5V":["J1.1","R1.1"],"A":["R1.2","D1.2","J3.1"],"GND":["D1.1","J1.2","J3.2"]},it())
go('leds_behind_unknown_reg',{**base,"U1":("Regulator_Linear:AMS1117-3.3","AMS1117-3.3")},{"+5V":["J1.1","U1.3"],"VOUT":["U1.2","R1.1"],"A":["R1.2","D1.2"],"GND":["D1.1","J1.2","U1.1"]},it())
go('two_fuses_parallel',{**base,"F1":F,"F2":F},{**N,"+5V":["J1.1","F1.1","F2.1"],"VF":["F1.2","F2.2","R1.1"]},it())
go('polyfuse',{**base,"F1":("Device:Polyfuse","500mA")},N,it())
go('divider_only',{"J1":HEADER2,"R1":R("10k"),"R2":R("10k")},{"+5V":["J1.1","R1.1"],"M":["R1.2","R2.1"],"GND":["R2.2","J1.2"]},{"loads":{"+5V":0.03}})
# DNP named elsewhere in the intent
go('dnp_filter',{"J1":HEADER2,"R1":R("10k"),"C1":"100n","R2":R("10k")},{"+5V":["J1.1","R1.1"],"M":["R1.2","C1.1","R2.1"],"GND":["C1.2","J1.2","R2.2"]},{"loads":{"+5V":0.03},"filters":[{"r":"R1","c":"C1","fc":"159±20%"}]},[("C1","dnp")])
go('dnp_reg',{"J1":HEADER2,"U1":("Regulator_Linear:LM317_TO-220","LM317"),"R1":R("240"),"R2":R("720")},{"+12V":["J1.1","U1.3"],"+5V":["U1.2","R1.1"],"ADJ":["U1.1","R1.2","R2.1"],"GND":["R2.2","J1.2"]},{"loads":{"+5V":0.03},"regulators":{"U1":{"vref":1.25,"want":"5±5%"}},"parts":{"U1":{"theta_ja":50}}},[("U1","dnp")])
go('dnp_supply_conn',{**base,"J2":HEADER2},{"+5V":["J1.1","J2.1","R1.1"],"A":["R1.2","D1.2"],"GND":["D1.1","J1.2","J2.2"]},it(),[("J1","dnp")])
