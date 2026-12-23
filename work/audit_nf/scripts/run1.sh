cd /tmp; for v in new main; do python3 /a/scripts/p1.py $v > /a/p1_$v.txt 2>&1; done
for v in main new; do python3 /a/scripts/d1.py $v > /a/d1_$v.txt 2>&1; done; echo ALLDONE > /a/run1.done
