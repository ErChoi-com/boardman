import sys,os,shutil,csv,io,re,json,subprocess
from pathlib import Path
sys.path[:0]=['/pc/tests/outside']
import check_package as cp, faults
W=Path('/tmp/pk'); W.mkdir()
def rows(d,k):
    for f in sorted(d.glob('*.csv')):
        r=cp.table(f.read_bytes()); c={a:i for a,(i,_) in cp.columns(r).items()}
        if ('x' in c)==(k=='positions') and 'ref' in c: return f,r,c
def wr(f,r):
    o=io.StringIO(); csv.writer(o).writerows(r); f.write_text(o.getvalue(),newline='')
n=0
def case(src):
    global n; n+=1; d=W/f'c{n}'; shutil.copytree(src,d); return d
def rep(tag,r,ids=None):
    print('##',tag,'=>',r['verdict'])
    for c in r['checks']:
        if ids and c['id'] not in ids: continue
        if c['status']!='passed' or ids: print('   ',c['id'],c['status'],'|',' ; '.join(c['problems'][:2])[:330],'| ?',' ; '.join(c['not_checked'][:2])[:200],'| n:',' ; '.join(c['notes'][:4])[:300] if ids else '')
def board_edit(src,fn,ending='.kicad_pcb'):
    global n; n+=1; d=W/f'p{n}'; shutil.copytree(src,d,ignore=shutil.ignore_patterns('fab','3dmodels','.*'))
    f=next(x for x in sorted(d.glob('*'+ending))); t=f.read_text(); u=fn(t); assert u!=t,'edit did nothing'; f.write_text(u); return d
def fpedit(t,ref,fn,kind='footprint'):
    for m in re.finditer(r'^\t\(%s\b.*?^\t\)$'%kind,t,re.M|re.S):
        if f'(property "Reference" "{ref}"' in m[0]: return t[:m.start()]+fn(m[0])+t[m.end():]
    return t
