import faulthandler
from com import *
import gc
from a4s import mk
BAD=[{"op":"net_class","name":"Default","track_width_mm":0.7,"clearance_mm":1e9}]
NEW=[{"op":"net_class","name":"HV","track_width_mm":0.7},{"op":"move","ref":"NO","x_mm":1,"y_mm":1}]
def run(ops,keep,save,n=200):
    d,b=mk(); k=None; import asyncio
    for i in range(n):
        try:
            if keep=='mcp': 
                try: asyncio.run(app.mcp.call_tool('pcb_apply',{'board_path':b,'ops':ops}))
                finally: pass
            else: batch.pcb_apply(b,ops)
        except Exception as e:
            if keep is True: k=e
        if save and i%3==0: board.add_text(b,'q',5,5)
        open('/tmp/n','w').write(str(i))
V={'BAD keep save':(BAD,True,1),'BAD drop save':(BAD,False,1),'BAD via mcp server':(BAD,'mcp',1),'NEW via mcp server':(NEW,'mcp',1)}
for n,a in V.items():
    r=[]
    for j in range(8):
        sys.stdout.flush(); p=os.fork()
        if not p:
            try: run(*a)
            except BaseException: traceback.print_exc()
            sys.stdout.flush(); os._exit(0)
        st=os.waitpid(p,0)[1]; r.append(f"SIG{st&127}@{open('/tmp/n').read()}" if st else 'ok')
    print('##',n,r,flush=True)
