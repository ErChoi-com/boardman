exec(open('/a/scripts/e1.py').read().split("# range used")[0])
rr={"rails":{"+3V3":{"nom":3.3,"min":3.2,"max":3.4},"+3.3VA":{"nom":3.3,"min":3.2,"max":3.4}},"loads":{"+3V3":0.05,"+3.3VA":0.01},"sources":["+3V3"],"parts":{"FB1":{"i_max":0.5}}}
for i,x in enumerate((rr,{**rr,"rails":{"+3V3":rr["rails"]["+3V3"]},"loads":{"+3V3":0.05}})):
  go(f'3 ferrite between +3V3 and +3.3VA, {i}',{**B,"FB1":("Device:FerriteBead","600R"),"C1":"1u 6.3V","R1":"10k"},pw(**{"+3V3":["FB1.1"],"+3.3VA":["FB1.2","C1.1","R1.1"],"GND":["C1.2","R1.2"]}),x)
print('==== check_stress / check_board only')
def go2(name,parts,nets,x):
    n[0]+=1; sch=V.schematic(W/str(n[0]),parts,nets)
    s=check_stress(sch,x); print('##',name,s['status'],[(f['check'],f['part'],f['value'],f['limit'],f['ok']) for f in s['findings']],[(q['check'],q['part'],q['why'][:130]) for q in s['needs']])
    print('  CV',{k:v for k,v in check_voltages(sch,rails={a:b['nom'] for a,b in x['rails'].items()}).items() if k in('status','nets','violations')})
for i,x in enumerate((rr,{**rr,"rails":{"+3V3":rr["rails"]["+3V3"]},"loads":{"+3V3":0.05}},{**rr,"rails":{"+3V3":rr["rails"]["+3V3"],"+3.3VA":{"nom":3.0,"min":2.9,"max":3.1}}})):
  for fp in("Device:FerriteBead","Device:Fuse"):
    go2(f'{fp} between two rails {i}',{**B,"FB1":(fp,"600R"),"C1":"1u 6.3V","R1":"10k"},pw(**{"+3V3":["FB1.1"],"+3.3VA":["FB1.2","C1.1","R1.1"],"GND":["C1.2","R1.2"]}),x)
