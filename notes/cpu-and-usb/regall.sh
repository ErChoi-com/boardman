# usage: regall.sh outdir ; every firmware suite on $S/wtreg as checked out: two lanes in kc, one in kc2
S=/tmp/claude-0/s/593797101788/scratchpad; o=$1; mkdir -p $o; rm -f $o/done; . $S/env.sh; export TRACEWRIGHT_LINUX=$S/vm/k TINYUSB_PATH=$S/src/tinyusb; cd $S/wtreg
one(){ timeout 1200 $S/$1 python3 -m pytest -q -p no:cacheprovider tests/$2.py > $o/$2.txt 2>&1; echo "$2 exit $? $(tail -1 $o/$2.txt)" >> $o/done; }
(for t in test_usb test_bench test_run_firmware test_firmware_inputs; do one k $t; done) &
(for t in test_cosim_gamepad test_cosim_rc test_firmware; do one k $t; done) &
(for t in test_backends test_fwsim_avr test_fwsim_rp2040 test_usbip; do one k2 $t; done) &
wait; echo ALL >> $o/done; cat $o/done
