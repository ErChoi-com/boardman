import sys,json,shutil,time,traceback
from pathlib import Path
sys.path.insert(0,sys.argv[1]); tag=sys.argv[2]; only=sys.argv[3:]
import kicad_mcp
from kicad_mcp import design_check as D, edge_check as E
L={'gamepad':'/ex/gamepad-two-stick/board','nodex':'/ex/NodeX-F407/NodeX-F407'}
dm='/usr/share/kicad/demos/'
for n in ('pic_programmer','complex_hierarchy','ecc83','interf_u','stickhub','video','openair-max','multichannel','tiny_tapeout','cm5_minima','kit-dev-coldfire-xilinx_5213','sonde xilinx','royalblue54L_feather','simulation/rectifier','simulation/class-d','simulation/power_supplies/LM317_power_supply','simulation/power_supplies/buck_conv','simulation/laser_driver'): L[n]=dm+n
for n,src in L.items():
    if only and n not in only: continue
    src=Path(str(src).replace('/ex',sys.argv[1]+'/examples'))
    d=Path('/tmp/p')/tag/n.replace('/','_'); shutil.rmtree(d,ignore_errors=True); shutil.copytree(src,d)
    for pro in sorted(d.glob('*.kicad_pro')):
        if not pro.with_suffix('.kicad_sch').exists(): continue
        t=time.time()
        try: r=D.check_board(str(pro.with_suffix('.kicad_sch')))
        except Exception as e: r={'EXC':f'{type(e).__name__}: {e}','tb':traceback.format_exc()[-900:]}
        try: ec=E.check_edge_connectors(str(pro.with_suffix('.kicad_pcb'))) if pro.with_suffix('.kicad_pcb').exists() else None
        except Exception as e: ec=str(e)
        key=n.replace('/','_')+'__'+pro.stem
        Path('/o/demo').mkdir(exist_ok=True)
        Path(f'/o/demo/{tag}__{key}.json').write_text(json.dumps({'cb':r,'ec':ec,'t':time.time()-t},default=str,indent=1))
        print(tag,key,r.get('status',r.get('EXC')),round(time.time()-t),flush=True)
