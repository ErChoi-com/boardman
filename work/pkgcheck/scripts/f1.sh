cd /repo; for b in $BS; do echo "##### $b"; python3 /repo/tests/outside/faults.py /w/good/$b/fab/jlcpcb /w/good/$b $A; echo rc=$?; done
