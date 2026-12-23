import faulthandler
from com import *
from a4s import mk
from kicad_mcp import rules as RL
BAD=[{"op":"net_class","name":"Default","track_width_mm":0.7,"clearance_mm":1e9}]
def log(s): open('/tmp/n','w').write(s)
def natural():
    d,b=mk()
    for i in range(4):
        log(f'fail{i}')
        try: batch.pcb_apply(b,BAD)
        except RuntimeError: pass
        log(f'after{i}'); board.add_text(b,'q',5,5); log(f'text{i}'); RL.list_net_classes(b)
def hold(what):
    def f():
        d,b=mk()
        for i in range(6):
            bd=app.load(b); ns=RL._net_settings(bd); 
            h={'ns':lambda:ns,'default':lambda:ns.GetDefaultNetclass(),'classes':lambda:ns.GetNetclasses(),'ds':lambda:bd.GetDesignSettings(),'board':lambda:bd,'eff':lambda:ns.GetEffectiveNetClass('N')}[what]()
            del ns,bd; log(f'drop{i}'); app.drop_boards([b]); log(f'del{i}'); del h; log(f'text{i}'); board.add_text(b,'q',5,5)
    return f
V={'natural':natural}|{'hold '+w:hold(w) for w in('ns','default','classes','ds','board','eff')}
for n,f in V.items():
    r=[]
    for j in range(8):
        sys.stdout.flush(); p=os.fork()
        if not p:
            try: f()
            except BaseException: traceback.print_exc()
            sys.stdout.flush(); os._exit(0)
        st=os.waitpid(p,0)[1]; r.append(f"SIG{st&127}@{open('/tmp/n').read()}" if st else 'ok')
    print('##',n,r,flush=True)
