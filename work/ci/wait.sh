until grep -q "^DONE" /tmp/claude-0/s/507577342354/scratchpad/ci/p0.txt && grep -q "^DONE" /tmp/claude-0/s/507577342354/scratchpad/ci/p1.txt; do sleep 20; done
