# cap findings of check_stress on the three boards, old _dielectric against new
import sys,glob,shutil,tempfile,os,re
from pathlib import Path
sys.path.insert(0,'tests')
import kicad_mcp.stress as ST
import importlib.util as u
src=open('/n/stress_old.py').read(); i=src.index('def _dielectric'); j=src.index('def _cap_rating')
ns={'re':re,'_is_polarised':ST._is_polarised}; exec(src[i:j],ns)
import test_board_e2e as E
new=ST._dielectric; root=os.getcwd()
def run(name,s,it):
    out={}
    for tag,f in (('old',ns['_dielectric']),('new',new)):
        ST._dielectric=f; r=ST.check_stress(s,it)
        out[tag]=(r.get('status',r.get('passed')),{(x['check'],x['part']):(x['ok'],x['value'],x['limit'],x['formula'][-16:]) for x in r['findings'] if x['check']=='cap_voltage'},sorted((x['check'],x['part']) for x in r['findings'] if not x['ok']))
    print('=====',name,out['old'][0],'->',out['new'][0],len(out['new'][1]),'caps; fails',out['old'][2],'->',out['new'][2])
    for k,v in out['new'][1].items():
        if v!=out['old'][1].get(k): print('  ',k,out['old'][1].get(k),'->',v)
for name in ('gamepad-two-stick/board/gamepad','NodeX-F407/NodeX-F407/NodeX-F407'):
    d=Path(tempfile.mkdtemp())/'p'; p=Path(root)/'examples'/(name+'.kicad_sch'); shutil.copytree(p.parent,d)
    its=[x for x in glob.glob(str(p.parent.parent/'**/*intent*.json'),recursive=True)]; print(its)
    run(name,str(d/p.name),its[0] if its else None)
os.chdir(tempfile.mkdtemp()); s=E._project()['sch']
run('SenseNode',str(s),getattr(E,'INTENT',None))
