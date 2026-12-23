cp -n /usr/share/kicad/template/*lib-table /tmp/h/.config/kicad/10.0/ 
cd /n/snap/base; python3 -m pytest -q -p no:cacheprovider tests/test_analog_check.py::test_check_board_reports_the_analog_section "tests/test_board_e2e.py" -k "analog_section or 01 or 02 or 03 or 04 or 05 or 06 or 07"
