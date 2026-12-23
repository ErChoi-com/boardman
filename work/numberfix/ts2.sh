#!/bin/sh
# ts2.sh <name> <pytest args>: tests on the frozen copy of 809c31a
N=/tmp/claude-0/s/507577342354/scratchpad/numberfix; n=$1; shift
rm -rf $N/snap/$n; cp -r $N/fz $N/snap/$n
docker exec -w /n/snap/$n numberfix-kicad timeout ${TMO:-3000} python3 -m pytest -q -p no:cacheprovider "$@" > $N/$n.log 2>&1
