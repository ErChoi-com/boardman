N=/tmp/claude-0/s/507577342354/scratchpad/numberfix
while pgrep -f "ts.sh x1" >/dev/null; do sleep 5; done
$N/ts2.sh x2 tests/test_board_e2e.py -k "test_0 and not 09 and not 08"
docker exec -w /n/fz numberfix-kicad python3 -c "import sys; sys.path.insert(0,'/n/fz'); sys.argv=['x','sense','gamepad','nodex']; exec(open('/n/s/sums.py').read())" > $N/x3.log 2>&1
$N/ts2.sh x4 tests/test_stress.py tests/test_analog_check.py tests/test_netlist_design.py
echo done > $N/x.done
