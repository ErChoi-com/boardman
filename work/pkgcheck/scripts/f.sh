cd /repo; for b in $*; do echo "##### $b"; python3 /repo/tests/outside/faults.py /w/good/$b/fab/jlcpcb /w/good/$b; echo rc=$?; done
