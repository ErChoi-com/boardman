#!/bin/sh
# t.sh <container 1|2> <base|now> <name> <pytest args>: base = 1684ddf with my tests
N=/tmp/claude-0/s/507577342354/scratchpad/numberfix; W=/home/user/tracewright/.claude/worktrees/agent-ab406dc9ba915a377
c=numberfix-kicad; [ $1 = 2 ] && c=numberfix-kicad2; b=$2; n=$3; shift 3
rm -rf $N/snap/$n; mkdir -p $N/snap/$n; tar c -C $W --exclude=./.git . | tar x -C $N/snap/$n
[ $b = base ] && { rm -rf $N/snap/$n/kicad_mcp; cp -r $N/fzb/kicad_mcp $N/snap/$n/; }
docker exec -w /n/snap/$n $c timeout 3000 python3 -m pytest -q -p no:cacheprovider "$@" > $N/$n.log 2>&1
