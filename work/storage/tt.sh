#!/bin/bash
# tt.sh <git rev or .> <test module> [name filter]: run the working tree's tests on that code, small tmpfs at /small
S=/tmp/claude-0/s/507577342354/scratchpad/storage; R=/home/user/tracewright/.claude/worktrees/agent-a0ea235d4439c7675
TR=$(mktemp -d $S/tree.XXXX); trap "rm -rf $TR" EXIT; if [ "$1" = . ]; then cp -r $R/kicad_mcp $TR/; else git -C $R archive $1 kicad_mcp | tar x -C $TR; fi
cp -r $R/tests $TR/; cp $R/*.* $TR/ 2>/dev/null; mkdir -p $TR/examples
cat > $S/only.py <<'P'
import sys,runpy,importlib
sys.path[:0]=['/repo','/repo/tests']; import run_tests
m=importlib.import_module(sys.argv[1]); want=sys.argv[2].split(','); bad=0
for n,f in sorted(vars(m).items()):
    if n.startswith('test_') and any(w in n for w in want):
        ok,msg=run_tests.run_one(f); bad+=not ok; print('PASS' if ok else 'FAIL',n); print('' if ok else '\n'.join(msg.splitlines()[-9:]))
sys.exit(bad)
P
if [ -n "$3" ]; then C="python3 /st/only.py $2 $3"; else C="python3 tests/run_tests.py $2"; fi
DARGS="--tmpfs /small:size=2m $DARGS" $S/d.sh $TR "mkdir -p ~/.config/kicad/10.0; cp /usr/share/kicad/template/??*-lib-table ~/.config/kicad/10.0/; $C" | cut -c1-420
