#!/bin/sh
# ts.sh <name> <pytest args>: tests on a frozen copy of the worktree, log in <name>.log
N=/tmp/claude-0/s/507577342354/scratchpad/numberfix; n=$1; shift
rm -rf $N/snap/$n; mkdir -p $N/snap/$n
cd /home/user/tracewright/.claude/worktrees/agent-ab406dc9ba915a377 && tar c --exclude=./.git . | tar x -C $N/snap/$n
docker exec -w /n/snap/$n numberfix-kicad timeout ${TMO:-3000} python3 -m pytest -q -p no:cacheprovider "$@" > $N/$n.log 2>&1
