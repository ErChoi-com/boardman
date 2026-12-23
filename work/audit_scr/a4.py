import faulthandler; faulthandler.enable()
from com import *
import gc
from kicad_mcp import rules as RL
def mk():
    d=new('a'); s,b=files(d); RL.set_net_class(str(b),'P',track_width_mm=0.3,nets=['N']); board.add_text(str(b),'x',5,5)
    board.place_footprint(str(b),"Resistor_SMD:R_0805_2012Metric","R1","1k",10,10); return d,str(b)
def s1_fail_in_netclass():
    d,b=mk()
    for i in range(300):
        try: batch.pcb_apply(b,[{"op":"net_class","name":"Default","track_width_mm":0.7,"clearance_mm":1e9}])
        except RuntimeError as e: keep=e
        if i%3==0: board.add_text(b,'q',5,5)
def s2_hold_ns():
    d,b=mk(); 
    for i in range(300):
        ns=app.load(b).GetDesignSettings().m_NetSettings; nc=RL._classes(app.load(b))
        app.drop_boards([b]); ns.GetNetclasses(); del ns,nc; gc.collect() if i%20==0 else 0
def s3_hold_fp():
    d,b=mk(); L=[]
    for i in range(200):
        L.append([*app.load(b).GetFootprints()][0]); app.drop_boards([b]); 
        if i%5==0:
            for f in L: f.GetBoard() and f.GetBoard().GetDesignSettings().m_NetSettings.GetDefaultNetclass().GetTrackWidth()
            L.clear()
def s4_direct_board():
    d,b=mk()
    for i in range(100):
        x=pcbnew.LoadBoard(b); app.load(b); app.drop_boards([b]); x.SynchronizeNetsAndNetClasses(True); RL.net_class_widths(x,None); del x
def s5_random():
    d,b=mk(); held=[]
    import random; R=random.Random(int(os.environ.get('SEED','1')))
    for i in range(250):
        try: batch.pcb_apply(b,[{"op":"net_class","name":"L%d"%i,"track_width_mm":0.7,"patterns":["X*"]},{"op":"rules","min_clearance_mm":0.2},{"op":"place","footprint":"Resistor_SMD:R_0805_2012Metric","ref":"R%d"%(i+5),"value":"1","x_mm":20,"y_mm":20}]+([{"op":"move","ref":"NO","x_mm":1,"y_mm":1}] if R.random()<.6 else []))
        except RuntimeError as e: 
            if R.random()<.5: held.append(e)
        if R.random()<.2: held.clear()
        if R.random()<.2: held.append(app.load(b))
for n in sys.argv[1:]:
    sys.stdout.flush(); p=os.fork()
    if not p:
        try: globals()[n](); print('   end',n,flush=True)
        except BaseException: traceback.print_exc()
        sys.stdout.flush(); gc.collect(); os._exit(0)
    st=os.waitpid(p,0)[1]; print('##',n,'signal',st&127,'rc',st>>8,flush=True)
