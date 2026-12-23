cd /repo; for t in test_router_negotiate test_fw_props; do echo "== $t"; timeout 250 python3 tests/run_tests.py $t 2>&1 | tail -12 | cut -c1-250; done
grep -n "^import pytest\|pytest" tests/test_router_negotiate.py tests/test_fw_props.py | head -4
python3 -m pytest -q -p no:cacheprovider tests/test_router_negotiate.py tests/test_fw_props.py 2>&1 | tail -8 | cut -c1-250
