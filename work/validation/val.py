import sys
sys.path.insert(0,'/repo')
from kicad_mcp import simulate as S
from kicad_mcp.design_check import _Board
class B(_Board):
    def __init__(s,v): s.parts={'R1':{'value':v}}
for v in ['1M','1M5','2.2M','1Meg','10k','10K','4k7','4K7','4R7','0R1','R47','100R','10 k','10 kΩ','100 nF','100nF','10µF','10μF','10uF','4u7','4n7','2p2','2m2','100m','1m','0.1u','1,5k','5.1k 1%','1k5 1%','10Ω','1G','1T','100n/50V','4.7uH','12pF','1MΩ','1Mohm','DNP','10k/1%','5mR','5mΩ','20mOhm','1H','10mH','47N','22P']:
    try: r=B(v).value('R1')
    except Exception as e: r=str(e)[:60]
    print(repr(v),r)
