cd /repo; C=/repo/tests/outside/check_package.py
for b in sensenode gamepad nodex th2; do echo "##### $b"; CHECK_PACKAGE_DEBUG=1 python3 $C /w/good/$b/fab/jlcpcb /w/good/$b; echo rc=$?; done
