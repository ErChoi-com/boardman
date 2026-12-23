import sys,os,json,shutil,re;src=sys.argv[1];sys.path[:0]=[src,src+'/tests']
from pathlib import Path
import kicad_mcp
from kicad_mcp import design_check as DC, fab as F
from kicad_mcp.hierarchy import add_sheet
from kicad_mcp.project import create_project
from kicad_mcp.board import set_board_outline
fp=getattr(F.fab_package,'fn',F.fab_package);cb=getattr(DC.check_board,'fn',DC.check_board)
W=Path(sys.argv[2]);mode=sys.argv[3]
if mode=='make':
    shutil.rmtree(W,ignore_errors=True);W.mkdir();(W/'deep/er').mkdir(parents=True)
    p=create_project(str(W/'h'),'h');add_sheet(p['schematic'],'child');set_board_outline(p['board'],0,0,20,20)
    # sub-sheet moved outside the project folder
    (W/'shared').mkdir();shutil.move(W/'h/child.kicad_sch',W/'shared/child.kicad_sch')
    s=W/'h/h.kicad_sch';s.write_text(s.read_text().replace('"child.kicad_sch"','"../shared/child.kicad_sch"'))
    (W/'deep/er/link').symlink_to(W/'h',target_is_directory=True)
    (W/'files').mkdir()
    for e in('kicad_sch','kicad_pcb','kicad_pro'):(W/f'files/h.{e}').symlink_to(W/f'h/h.{e}')
L=W/'deep/er/link';R=W/'h';I=W/'files'
sk=[s for s in DC._SECTIONS if s!='erc']
def lc(d): v=DC.last_check(str(d/'h.kicad_pcb'));return (v['status'],v.get('why','')[:170])
if mode=='make':
    for d in(R,L,I): print('design_files',d.relative_to(W),sorted(DC.design_files(d/'h.kicad_sch',d/'h.kicad_pcb')))
    cb(str(L/'h.kicad_pro'),skip=sk)
    for d in(L,R,I):print('last_check via',d.relative_to(W),lc(d))
    ch=W/'shared/child.kicad_sch';o=ch.read_text();ch.write_text(o+'\n');print('sheet edited, last_check via link',lc(L),'| real',lc(R));ch.write_text(o)
    r=fp(str(L/'h.kicad_pcb'),waive=['all']);print('manifest made_from',sorted(json.load(open(Path(r['dir'])/'fab-manifest.json'))['made_from']))
for d in(L,R):
    o=F._left_behind(d/'h.kicad_pcb',d/'fab/jlcpcb');print('left_behind via',d.relative_to(W),[(x['outdated'],x['why'][:160]) for x in o],'note written',(R/'fab/jlcpcb/OUT-OF-DATE.txt').exists())
if mode!='make': print('last_check (record of the older version) via link',lc(L),'| real',lc(R))
else:
    ch.write_text(o:=ch.read_text()+'\n');print('edited sheet: left_behind via link',[(x['outdated'],x['why'][:120]) for x in F._left_behind(L/'h.kicad_pcb',L/'fab/jlcpcb')]);ch.write_text(o[:-1])
# Windows rules
import ntpath
try: ntpath.relpath('D:\\lib\\a.kicad_sch','C:\\p')
except ValueError as e:print('ntpath.relpath over drives: ValueError',e)
