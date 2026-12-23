import sys,subprocess; sys.path[:0]=['/n/snap/c1','/n/snap/c1/tests']
import test_sch_connectivity as T, os
from kicad_mcp import project as PR
os.makedirs('/tmp/q',exist_ok=True); os.chdir('/tmp/q')
r=PR.create_project('/tmp/q','t'); s=r.get('schematic') or '/tmp/q/t.kicad_sch'
T._wired(s); T._own_drawing(s,'R2','R_1')
t=open(s).read(); print(t[:5200]); i=t.find('(lib_name'); print(t[i-200:i+300])
