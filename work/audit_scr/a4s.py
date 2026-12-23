from com import *
from kicad_mcp import rules as RL
def mk():
    d=new('a'); s,b=files(d); RL.set_net_class(str(b),'P',track_width_mm=0.3,nets=['N']); board.add_text(str(b),'x',5,5)
    board.place_footprint(str(b),"Resistor_SMD:R_0805_2012Metric","R1","1k",10,10); return d,str(b)
