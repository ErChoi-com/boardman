#!/bin/bash
# nodex.sh <tag> <repo path in container>: rebuild the NodeX schematic with that code, then the drawing check
set -e
tag=$1; code=$2
d=/s/work/nx_$tag/ex/NodeX-F407
rm -rf /s/work/nx_$tag; mkdir -p $d
cp $code/examples/NodeX-F407/build.py $d/
cd $d
PYTHONPATH=$code:/s/pydeps python3 build.py > build.log 2>&1 || { tail -20 build.log; exit 1; }
PYTHONPATH=$code:/s/pydeps python3 - <<PY
import json
from kicad_mcp.sch_drawing_check import check_drawing
r = check_drawing("$d/NodeX-F407/NodeX-F407.kicad_sch")
from collections import Counter
print("DRAWING", r["passed"], dict(Counter((i["sheet"], i["kind"]) for i in r["issues"])))
rep = json.loads(open("build.log").read().rsplit("\n", 2)[0]) if False else None
PY
grep -E '"(wired|labelled)"' build.log | tr -d '\n '; echo
