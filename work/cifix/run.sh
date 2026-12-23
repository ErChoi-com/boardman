#!/bin/sh
# run.sh <timeout> <cmd...>  in the KiCad container, worktree at /repo
S=/tmp/claude-0/s/507577342354/scratchpad; WT=/home/user/tracewright/.claude/worktrees/agent-a2b2aa1b215977484
t=$1; shift; WT=${REPO:-$WT}
M=""; [ -n "$MODELS" ] && M="-v $S/cifix/p3d/usr/share/kicad/3dmodels:/usr/share/kicad/3dmodels:ro"
exec timeout $t docker run --rm --init -u root -v $WT:/repo -v $S/py313:/py:ro -v $S/cifix/renode:/opt/renode:ro -v $S/cifix/x:/x $M $DOPT \
 -e HOME=/tmp/h -e PYTHONDONTWRITEBYTECODE=1 -e RENODE=$(ls -d $S/cifix/renode/renode_1.17.1-portable/renode | sed "s#$S/cifix/renode#/opt/renode#") \
 -w /repo cifix-kicad sh -c 'mkdir -p /tmp/h/.config/kicad/10.0; cp /usr/share/kicad/template/*-lib-table /tmp/h/.config/kicad/10.0/; P=$(python3 -c "import sysconfig;print(sysconfig.get_path(\"platlib\"))"); mkdir -p $P; echo /py > $P/py.pth; "$@"' sh "$@"
