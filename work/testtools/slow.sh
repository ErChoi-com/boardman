for s in 21 22 23; do PYTHONHASHSEED=$s python3 -u /repo/tests/run_tests.py test_bus_checks -k full_speed | grep -E "^(PASS|FAIL)|Error" | sed "s/^/slow $s: /"; done
