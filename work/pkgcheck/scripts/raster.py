"""KiCad's PDF plot of each copper layer, rasterised by pdfium, against my shapes rasterised by PIL."""
import sys,subprocess; sys.path.insert(0,'/repo/tests/outside'); import check_package as cp
from pathlib import Path
import pypdfium2 as pdfium, numpy as np
from PIL import Image, ImageDraw
S=40/25.4*25.4/1  # px per mm
S=30
import os
os.environ["PATH"]="/usr/bin:"+os.environ["PATH"]
for b,o,layers in (('th/thnode','thnode',['F.Cu','B.Cu']),('openair-max/One-Air-Max','One-Air-Max',['F.Cu','In2.Cu','B.Cu']),('tiny_tapeout/tinytapeout-demo','tinytapeout-demo',['F.Cu','B.Cu'])):
    for l in layers:
        subprocess.run(['kicad-cli','pcb','export','pdf','--mode-single','--black-and-white','--drill-shape-opt','0','-l',l,'-o','/tmp/x.pdf',f'/w/exp/{b}.kicad_pcb'],capture_output=True)
        pg=pdfium.PdfDocument('/tmp/x.pdf')[0]
        im=np.array(pg.render(scale=S*25.4/72,grayscale=True).to_pil().convert('L'))<128
        ext={'F.Cu':'gtl','B.Cu':'gbl','In2.Cu':'g2'}[l]
        f=next(Path('/w/exp/out-'+o+'/g').glob('*.'+ext)); sh=cp.read_gerber(f.name,f.read_bytes()).shape
        H,W=im.shape; img=Image.new('1',(W,H)); d=ImageDraw.Draw(img)
        for p in cp.pieces(sh):
            m=Image.new('1',(1,1))
            x0,y0,x1,y1=[v*S for v in p.bounds]; bx=(int(x0)-1,int(-y1)-1)
            w,h=int(x1-x0)+4,int(y1-y0)+4
            t=Image.new('1',(w,h)); td=ImageDraw.Draw(t)
            q=lambda r:[(x*S-bx[0]-.5,-y*S-bx[1]-.5) for x,y in r.coords]
            td.polygon(q(p.exterior),fill=1)
            for r in p.interiors: td.polygon(q(r),fill=0)
            img.paste(1,bx,t)
        me=np.array(img)
        # tolerate one pixel at edges
        def er(a):
            r=a.copy()
            for dx,dy in ((0,1),(1,0),(0,-1),(-1,0),(1,1),(-1,-1),(1,-1),(-1,1)): r&=np.roll(a,(dx,dy),(0,1))
            return r
        diff=er(er(im^me))
        print(o,l,'pdf %.2f mm2'%(im.sum()/S/S),'mine %.2f'%(me.sum()/S/S),'exact %.2f'%sh.area,'thick differences px',int(diff.sum()),flush=True)
