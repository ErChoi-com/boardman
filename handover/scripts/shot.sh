#!/bin/bash
# shot.sh <tag>: render /s/work/<tag>/sensenode.kicad_sch with its drawing sheet to img/<tag>/sheet.png
S=/tmp/claude-0/s/788662904895/scratchpad; t=$1
docker exec -e HOME=/root kc bash -c "mkdir -p /s/img/$t/svg && kicad-cli sch export svg -o /s/img/$t/svg --no-background-color /s/work/$t/sensenode.kicad_sch >/dev/null 2>&1; chmod -R a+rwX /s/img/$t; rm -f /s/work/$t/*.kicad_prl"
cd $S && python3 - <<PY
import sys, glob
S="$S"
sys.path.insert(0,S+"/pydeps"); sys.path.insert(0,"/home/user/tracewright/tests")
from playwright.sync_api import BrowserType
_l=BrowserType.launch
BrowserType.launch=lambda self,**k:_l(self,executable_path="/opt/pw-browsers/chromium",**k)
import _render
for f in glob.glob(S+"/img/$t/svg/*.svg"):
    _render.svg_to_png(f, S+"/img/$t/sheet.png", width=3000)
PY
