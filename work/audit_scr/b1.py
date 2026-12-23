from com import *
from kicad_mcp import routing as RT
def t1_fill_real_fail():
    d=new('a'); s,b=files(d); board.set_board_outline(str(b),0,0,60,60)
    for i in range(20): board.add_text(str(b),'x%d'%i,5+i,5)
    batch.pcb_apply(str(b),[{"op":"zone","net":"GND","layer":"B.Cu"}]); a=snap(d)
    lim(lambda: RT._fill(str(b)),3000)
    return diff(a,snap(d))
def t2_fill_ok():
    d=new('b'); s,b=files(d); board.set_board_outline(str(b),0,0,60,60)
    r=batch.pcb_apply(str(b),[{"op":"zone","net":"GND","layer":"B.Cu"},{"op":"net_class","name":"HV","track_width_mm":0.7}]); 
    return r['fill'],'HV' in (d/'b.kicad_pro').read_text(),'filled_polygon' in b.read_text()
def t3_drc_refill_in_tx():
    from kicad_mcp import cli_tools as C
    d=new('c'); s,b=files(d); board.set_board_outline(str(b),0,0,60,60); batch.pcb_apply(str(b),[{"op":"zone","net":"GND","layer":"B.Cu","fill":False}]); a=snap(d)
    try:
        with storage.transaction(): C.run_drc(str(b),refill_zones=True); mid=diff(a,snap(d)); 1/0
    except ZeroDivisionError: pass
    return mid,diff(a,snap(d))
go(globals())
