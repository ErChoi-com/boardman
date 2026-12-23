N=/tmp/claude-0/s/507577342354/scratchpad/numberfix
r(){ c=$1; n=$2; shift 2; rm -rf $N/snap/$n; cp -r $N/fzm $N/snap/$n; docker exec -w /n/snap/$n $c timeout 3000 python3 -m pytest -q -p no:cacheprovider "$@" > $N/$n.log 2>&1; }
( r numberfix-kicad m_a tests/test_design_check.py tests/test_validation_bugs.py tests/test_stress.py tests/test_intent_keys.py tests/test_analog_check.py tests/test_ci_parts.py ) &
( docker exec -w /n/fzm numberfix-kicad2 python3 -c "import sys; sys.path.insert(0,'/n/fzm'); sys.argv=['x','sense','gamepad','nodex']; exec(open('/n/s/sums.py').read())" > $N/m_s.log 2>&1
  r numberfix-kicad2 m_b tests/test_check_board.py tests/test_order_matches_schematic.py
  r numberfix-kicad2 m_c tests/test_board_e2e.py -k "test_07" ) &
wait
