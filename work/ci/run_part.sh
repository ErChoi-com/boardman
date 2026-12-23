# run_part.sh NAME PARITY: every second test file, a process each
i=0
for f in tests/test_*.py; do i=$((i+1)); [ $((i%2)) = "$2" ] || continue
 s=$(date +%s); timeout 5400 python3 -m pytest $f -p measure -p no:cacheprovider -q -rfEs > /tmp/o.txt 2>&1; echo "$f $(($(date +%s)-s))s $(tail -1 /tmp/o.txt)"; grep -E "^(FAILED|ERROR|SKIPPED)" /tmp/o.txt | cut -c1-220; done; echo DONE
