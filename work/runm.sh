mkdir -p /tmp/h; export HOME=/tmp/h
SP=$(python3 -c "import site;print(site.getusersitepackages())"); mkdir -p $SP; echo /py > $SP/py.pth
cd /repo && python3 -m pytest tests/test_ci_parts.py tests/test_validation_bugs.py tests/test_design_check.py -q -p no:cacheprovider 2>&1 | tail -15
cd /repo; git status -s | head -3
