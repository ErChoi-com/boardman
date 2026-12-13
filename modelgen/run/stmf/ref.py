import sys
from pathlib import Path
sys.path.insert(0, "gen_stmf")
sys.argv=["x"]*6
from compare import official, suites_loading
R=Path("renode/shadow_stmf").resolve()
base=official(Path("run/plat/robot_output.xml"))
for chip in ["stm32f103","stm32f4","stm32f746","stm32f777"]:
    s=suites_loading(chip,R/"tests",R)
    names={x.name for x in s}
    p=sorted(k for k,v in base.items() if v=="PASS" and k[0] in names)
    from collections import Counter
    print(chip,len(p),Counter(k[0] for k in p))
