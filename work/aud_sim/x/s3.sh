. /w/env.sh; cd /w/x
for R in /w/old /w/new; do for a in "wildread 0.1" "wildread 0.5" "f_nul 0.02" "f_nul 0.1" "jump_ff 0.1"; do ROOT=$R timeout 400 python3 s3.py $a 2>&1 | grep -vi swig; done; done
