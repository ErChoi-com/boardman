import sys,tempfile,json
from pathlib import Path
sys.path[:0]=['/a/wt8','/a/wt8/tests']
import _validation as V
from kicad_mcp.check_voltages import check_voltages
from kicad_mcp.stress import check_stress
from kicad_mcp.design_check import check_board
W=Path(tempfile.mkdtemp()); n=[0]
D=('(dnp no)','(dnp yes)'); X=('(exclude_from_sim no)','(exclude_from_sim yes)')
SK=["erc","design","worst_case","signals","analog","drawing","pcb","copper"]
def go(name,parts,nets,it=None,edit=None,expect=None,board=True):
    n[0]+=1; print('##',name,flush=True)
    try:
        sch=V.schematic(W/str(n[0]),parts,nets)
        if edit:
            t=Path(sch).read_text()
            for ref,(old,new) in edit.items():
                i=t.index('(property "Reference" "%s"'%ref); j=t.rindex(old,0,i); t=t[:j]+new+t[j+len(old):]
            Path(sch).write_text(t)
        r=check_voltages(sch,rails={k:(v if not isinstance(v,list) else v[0]) for k,v in ((it or {}).get('rails') or {}).items()} or None,expect=expect or (it or {}).get('nets'))
        print('  CV',r['status'],'|',r['nets'],'| judged',r['judged'],'| viol',r['violations'],'| why',(r.get('why') or '')[:420])
        s=check_stress(sch,it)
        print('  ST',s['status'],[(f['part'],f['value'],f['limit'],f['ok']) for f in s['findings'] if f['check'] in('cap_voltage','resistor_power')],'| why',(s.get('why') or '')[:260],'| needs',[(x['part'],x['power_path'],x.get('gap')) for x in s['needs']])
        if board:
            b=check_board(sch,intent=it,skip=SK)
            print('  BD',b.get('status'),{k:(v.get('status'),(v.get('why') or '')[:300],(v.get('fails') or v.get('failures') or [])) for k,v in b['sections'].items() if k in('voltages','stress')})
    except Exception as e: print('  EXC',type(e).__name__,str(e)[:300],flush=True)
