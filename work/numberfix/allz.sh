N=/tmp/claude-0/s/507577342354/scratchpad/numberfix
until grep -q "^end" $N/d_old.log; do sleep 3; done
docker exec -w /tmp numberfix-kicad python3 /n/s/demo2.py /n/fz > $N/d_new.log 2>&1
docker exec -w /n/fz numberfix-kicad python3 -c "import sys; sys.path.insert(0,'/n/fz'); sys.argv=['x','sense','gamepad','nodex']; exec(open('/n/s/sums.py').read())" > $N/z3.log 2>&1
$N/ts2.sh z1 tests/test_check_voltages.py tests/test_bus_checks.py tests/test_design_check.py tests/test_validation_bugs.py
$N/ts2.sh z2 tests/test_stress.py tests/test_check_board.py tests/test_intent_keys.py tests/test_analog_check.py tests/test_validation_numbers.py tests/test_validation_faults.py
$N/ts2.sh z4 tests/test_board_e2e.py -k "test_0 and not 09 and not 08"
echo done > $N/z.done
