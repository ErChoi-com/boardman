#!/bin/sh
S=/tmp/claude-0/s/507577342354/scratchpad/storage; TESTS=$1 T=3400 $S/d.sh $S/new 'sh /st/suite.sh' > $S/full/$1.log 2>&1
