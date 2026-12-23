# wait up to ~9.5 min for something new: a finished CI job or the local weights
S=/tmp/claude-0/s/507577342354/scratchpad/ci; n0=$(cat $S/finished 2>/dev/null | wc -l)
for i in $(seq 1); do for r in 51080496224 51069780154 51068698317; do gh api repos/ErChoi-com/tracewright/actions/runs/$r/jobs --jq '.jobs[]|select(.status=="completed")|[.id,.name,.conclusion,.head_sha[:7],.started_at,.completed_at]|@tsv' | sed "s/^/$r /"; done > $S/finished.new; mv $S/finished.new $S/finished; [ $(wc -l < $S/finished) -gt $n0 ] && break; sleep 0; done
date -u +%H:%M; cat $S/finished; tail -n 1 $S/new_out.txt; wc -l < $S/m/new.jsonl
