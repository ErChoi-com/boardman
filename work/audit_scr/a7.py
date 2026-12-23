from com import *
import kicad_mcp.panelize as PN, inspect
def t1_panel():
    d=new('j'); s,b=files(d); board.set_board_outline(str(b),0,0,20,20); board.add_text(str(b),'x',5,5)
    out=d/'panel.kicad_pcb'; real=pcbnew.SaveBoard
    fn=PN.panelize if hasattr(PN,'panelize') else [f for n,f in vars(PN).items() if callable(f) and getattr(f,'__module__','')==PN.__name__ and 'rows' in inspect.signature(f).parameters][0]
    sg=inspect.signature(fn); print('  ',fn.__name__,list(sg.parameters)[:8])
    PN.pcbnew.SaveBoard=lambda p,bd,*a: False if 'panel' in str(p) else real(p,bd,*a)
    kw={'rows':1,'cols':2}
    for q in ('out_path','output','output_path','out'): 
        if q in sg.parameters: kw[q]=str(out)
    try: r=str(fn(str(b),**kw))[:250]
    finally: PN.pcbnew.SaveBoard=real
    return r,out.exists()
def t2_lock_midway():
    d=new('k'); s,b=files(d); a=snap(d)
    def opn(schematic_path): (d/'~k.kicad_sch.lck').write_text('{}'); return {}
    batch._OPS['opn']=(opn,{})
    try: batch.sch_apply(str(s),[{"op":"place","lib_id":"Device:R","at":[50,50]},{"op":"opn"},{"op":"place","lib_id":"Device:R","at":[80,50]}],verify=False)
    except Exception as e: return str(e)[:120],diff(a,snap(d))
def t3_tidy():
    from kicad_mcp import sch_project_more as M, custom_parts as C, sch_graphics_variants as G
    d=new('l'); s,b=files(d)
    t=d/'sym-lib-table'; t.write_text('(sym_lib_table\n'+''.join('  (lib (name "l%d")(type "KiCad")(uri "${KIPRJMOD}/l%d.kicad_sym")(options "")(descr ""))\n'%(i,i) for i in range(60))+')\n'); n0=t.stat().st_size
    fn=getattr(M,'library_table_edit',None) or next((f for n,f in vars(M).items() if callable(f) and 'lib' in n and 'add' in n and getattr(f,'__module__','')==M.__name__),None)
    print('  ',fn and (fn.__name__,str(inspect.signature(fn))))
    return n0
def t4_nested_rename():
    d=new('m'); s,b=files(d); sub=d/'sub'
    try:
        with storage.transaction():
            from kicad_mcp import cli_tools
            hierarchy.add_sheet(str(s),'N',file='c.kicad_sch'); 1/0
    except ZeroDivisionError: pass
    return sorted(p.name for p in d.iterdir())
go(globals())
