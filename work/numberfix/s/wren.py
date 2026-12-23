import sys; sys.path.insert(0,'/n/fz')
import glob,shutil
from kicad_mcp import design_check as D
shutil.copytree('/usr/share/kicad/demos','/tmp/demos',dirs_exist_ok=True)
p=glob.glob('/tmp/demos/**/vme-wren.kicad_sch',recursive=True)[0]
for x in D.check_design(p,{})['needs']:
    if x['check']=='i2c_order': print(x)
