from com import *
exec(open('/scr/c3.py').read().split('def t1_lock')[0].split('import *',1)[1]); exec('def nonroot'+open('/scr/c3.py').read().split('def nonroot')[1].split('def t2_')[0])
from kicad_mcp import cli_tools as C
def t1_kill_backup():
    d,s,b=ro('ra'); a=snap(d)
    def kill(): signal.signal(signal.SIGXFSZ,signal.SIG_DFL); resource.setrlimit(resource.RLIMIT_FSIZE,(len(a[s.name])+500,)*2); schematic.add_symbol(str(s),"Device:C",120,90)
    nonroot(kill); x=[p for p in Path('/tmp').glob('kicad_mcp_undo_*/*')]; return [str(p) for p in x],[p.read_bytes()==a[s.name] for p in x]
def t2_prl_cmds():
    from kicad_mcp import exports as X
    d=new('p'); s,b=files(d); board.set_board_outline(str(b),0,0,20,20); schematic.add_symbol(str(s),"Device:R",50,50); prl=d/'p.kicad_prl'; out={}
    for st in('none','own'):
        prl.unlink(missing_ok=True)
        if st=='own': prl.write_text('{"meta":{"version":3},"board":{"active_layer":3}}')
        a=snap(d)
        for n,f in (('drc',lambda:C.run_drc(str(b))),('erc',lambda:C.run_erc(str(s))),('rel',lambda:(os.chdir(d),C.run_drc('p.kicad_pcb'),os.chdir('/tmp'))),('pdf',lambda:app.cli('sch','export','pdf','-o','/tmp/o.pdf',str(s)))):
            f(); x=snap(d); out[st,n]=[k for k in diff(a,x)['added']+diff(a,x)['changed'] if 'prl' in k]
        try: C.run_drc(str(b),refill_zones=True); x=snap(d); out[st,'refill']=[k for k in diff(a,x)['added']+diff(a,x)['changed']]
        except Exception as e: out[st,'refill']=str(e)[:80]
    return out
def t3_value():
    d=new('v'); s,b=files(d); r=batch.sch_apply(str(s),[{"op":"place","lib_id":"Device:R","at":[50,50],"value":"10k\n1%"}],verify=False)
    try: return C.run_erc(str(s))['violations']
    except Exception as e: return 'ERC after sch_apply place value="10k\\n1%":',str(e)[-160:]
go(globals())
