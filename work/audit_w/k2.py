import sys,os,time
sys.path[:0]=['/repo']
import kicad_mcp; from kicad_mcp import project as PR
os.makedirs('/tmp/x'); b=PR.create_project('/tmp/x','t')
os.environ['DISPLAY']=':99'
for f in ('board','schematic','project'):
    f=b.get(f) or b['board'].replace('_pcb','_pro'); t=time.time(); print(PR.open_in_kicad(f)); PR._OPENED[-1].wait(); print(round(time.time()-t,2),'s exit',PR._OPENED[-1].returncode)
