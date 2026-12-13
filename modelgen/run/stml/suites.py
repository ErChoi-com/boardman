import sys
from pathlib import Path
sys.path.insert(0, "gen_stml")
import compare as C
R = Path("renode/shadow_stml").resolve()
base = C.official(Path("run/plat/robot_output.xml"))
for chip in sys.argv[1:]:
    s = C.suites_loading(chip, R/"tests", R)
    p = [k for k,v in base.items() if v=="PASS" and k[0] in {x.name for x in s}]
    print(chip, [x.name for x in s], len(p))
