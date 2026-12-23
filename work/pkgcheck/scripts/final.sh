cd /repo; for b in sensenode gamepad nodex th2; do echo "== $b"; python3 tests/outside/check_package.py /w/good/$b/fab/jlcpcb /w/good/$b | tail -1; done
echo "== nodex 1.5.0"; printf "import sys; sys.path[:0]=['/w/g15','/repo/tests/outside']\nimport check_package as c\nsys.exit(c.main(['/w/good/nodex/fab/jlcpcb','/w/good/nodex']))\n" > /tmp/old.py; python3 /tmp/old.py | tail -1
python3 -m pytest -p no:cacheprovider tests/outside -q -k "not sensenode and not demo" 2>&1 | tail -4
