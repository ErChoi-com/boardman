import sys; sys.path[:0]=['/repo/tests','/repo']
import _validation as V, tempfile, pathlib, re, subprocess
from kicad_mcp import schematic as SC, sexpr as S
def nets(sch):
    o=str(sch)+'.net'; subprocess.run(['kicad-cli','sch','export','netlist','-o',o,str(sch)],capture_output=True)
    return {str(S.first(x,'name')[1]):[f"{S.first(n,'ref')[1]}.{S.first(n,'pin')[1]}" for n in S.find(x,'node')] for x in S.walk(S.first(S.parse(open(o).read()),'nets'),'net')}
R="Device:R"
def mk(tag, f):
    d=pathlib.Path(tempfile.mkdtemp()); sch=V.schematic(d/'x',{f"R{i}":"1k" for i in range(1,5)},{"A":["R1.1"]}, nc=[]); f(sch); print(tag,nets(sch))
def a(s): SC.label_pin(s,"R2.1","VX"); SC.label_pin(s,"R3.1","VX",kind="global")
def b(s): SC.label_pin(s,"R2.1","+5V"); SC.connect_power(s,"R3.1","+5V")
def c(s): SC.label_pin(s,"R2.1","VX"); SC.label_pin(s,"R3.1","VX",kind="hierarchical")
mk("local+global",a); mk("local+power",b); mk("local+hier",c)
def d(s):
    b(s); SC.label_pin(s,"R4.1","+5V",kind="global")
mk("local+power+global",d)
