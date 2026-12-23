#!/bin/sh
S=/tmp/claude-0/s/507577342354/scratchpad/cifix; n=$1; shift
rm -rf $S/c_$n; git clone -q -b ci-fixes /home/user/tracewright $S/c_$n || exit 9
REPO=$S/c_$n MODELS=1 $S/run.sh 7000 sh -c 'cp /x/prlwatch.py /x/runlog.py /tmp/; exec python3 -c "
import sys; sys.path[:0]=[\"/repo\",\"/tmp\"]
import pytest; sys.exit(pytest.main(sys.argv[1:]))" -p prlwatch -p runlog -p no:cacheprovider -q -rfEs --timeout=3000 --durations=12 -W error::ResourceWarning "$@"' sh "$@" > $S/out_$n.txt 2>&1
