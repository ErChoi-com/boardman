"""crop.py <sheet under scratch> <ref> <out.png> [half_mm]: plot the sheet and crop round a part."""
import sys, subprocess, glob, os, re
S = "/tmp/claude-0/s/788662904895/scratchpad"
sys.path.insert(0, S + "/pydeps"); sys.path.insert(0, "/home/user/tracewright/tests")
from playwright.sync_api import BrowserType
_l = BrowserType.launch
BrowserType.launch = lambda self, **k: _l(self, executable_path="/opt/pw-browsers/chromium", **k)
import _render
from PIL import Image
sheet, ref, out = sys.argv[1], sys.argv[2], sys.argv[3]; half = float(sys.argv[4]) if len(sys.argv) > 4 else 18
cs = lambda p: p.replace(S, "/s")
tmp = S + "/img/_crop"; subprocess.run(["rm", "-rf", tmp]); os.makedirs(tmp)
r = subprocess.run(["docker", "exec", "-e", "HOME=/root", "kc", "bash", "-c",
    f"kicad-cli sch export svg --no-background-color -o {cs(tmp)} '{cs(sheet)}' >/dev/null 2>&1; chmod -R a+rwX {cs(tmp)}; rm -f '{os.path.dirname(cs(sheet))}'/*.kicad_prl; "
    f"cd /repo && PYTHONPATH=/repo python3 -c \"from kicad_mcp import schematic as SC; from kicad_mcp.sch_text import page; s=SC.Sch('{cs(sheet)}'); t=next(t for _,_,t in s.placed() if SC._prop(t,'Reference')=='{ref}'); i=SC._sym_summary(t); print(i['x_mm'], i['y_mm'], *page(s.text)['size'])\" 2>/dev/null | tail -1"], capture_output=True, text=True)
x, y, pw, ph = map(float, r.stdout.split()[-4:])
stem = os.path.splitext(os.path.basename(sheet))[0]
svg = [f for f in glob.glob(tmp + "/*.svg") if os.path.basename(f)[:-4].endswith(stem)] or glob.glob(tmp + "/*.svg")
W = 9000
png = _render.svg_to_png(svg[0], tmp + "/full.png", width=W)
im = Image.open(tmp + "/full.png"); k = im.size[0] / pw
im.crop((int((x - half) * k), int((y - half) * k), int((x + half) * k), int((y + half) * k))).resize((1100, 1100)).save(out); print(out, x, y)
