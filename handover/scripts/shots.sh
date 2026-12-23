#!/bin/bash
# shots.sh <root .kicad_sch under scratchpad> <out prefix under show/>: every sheet with its frame, PNG 3000 px wide
S=/tmp/claude-0/s/788662904895/scratchpad; root=$1; out=$2
tmp=$S/img/_shots_$$; rm -rf $tmp; mkdir -p $tmp
docker exec -e HOME=/root kc bash -c "kicad-cli sch export svg -o ${tmp/$S//s} --no-background-color ${root/$S//s} >/dev/null 2>&1; chmod -R a+rwX ${tmp/$S//s}; rm -f $(dirname ${root/$S//s})/*.kicad_prl"
cd $S && python3 - <<PY
import sys, glob, os
S="$S"; sys.path.insert(0,S+"/pydeps"); sys.path.insert(0,"/home/user/tracewright/tests")
from playwright.sync_api import BrowserType
_l=BrowserType.launch
BrowserType.launch=lambda self,**k:_l(self,executable_path="/opt/pw-browsers/chromium",**k)
import _render
for f in sorted(glob.glob("$tmp/*.svg")):
    name=os.path.splitext(os.path.basename(f))[0].split("-")[-1]
    _render.svg_to_png(f, S+"/show/${out}_"+name+".png", width=3000); print("${out}_"+name+".png")
PY
rm -rf $tmp
