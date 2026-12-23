for s in $SEEDS 1 2 3 4 5 6 7 8 9 10 11 12; do PYTHONHASHSEED=$s python3 -u /repo/tests/run_tests.py test_bus_checks -k full_speed | grep -E "^(PASS|FAIL)|Error" | sed "s/^/seed $s: /"; done
