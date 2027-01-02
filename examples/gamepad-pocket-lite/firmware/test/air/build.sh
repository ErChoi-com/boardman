#!/bin/sh
# build.sh FOLDER [SOURCES]: the two programs of this test. Needs Zephyr 4.2.0 with its "babblesim" group, and BSIM_OUT_PATH and BSIM_COMPONENTS_PATH as
# Zephyr's guide for the nrf52_bsim board sets them. SOURCES: another src folder, to try the test on a gamepad with a known fault.
set -e
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1"
out=$(cd "$1" && pwd)
src=$(cd "${2:-$here/../../src}" && pwd)
# the gamepad's own Bluetooth settings, without what names parts of the real chip
sed -n '/^# ---- Bluetooth/,/^# ---- cable/p' "$(dirname "$src")/prj.conf" | grep -v "TX_PWR" > "$out/air.conf"
grep "STACK_SIZE" "$(dirname "$src")/prj.conf" >> "$out/air.conf"
[ -x "$out/host/zephyr/zephyr.exe" ] || cmake -GNinja -B "$out/host" -S "$here/host" -DBOARD=nrf52_bsim $ZEPHYR_EXTRA
# a phone: it shows itself under another name of its own every few seconds (real ones: every quarter of an hour)
[ -x "$out/phone/zephyr/zephyr.exe" ] || cmake -GNinja -B "$out/phone" -S "$here/host" -DBOARD=nrf52_bsim -DCONFIG_BT_PRIVACY=y -DCONFIG_BT_RPA_TIMEOUT=7 $ZEPHYR_EXTRA
# one from before Bluetooth 4.2
[ -x "$out/old/zephyr/zephyr.exe" ] || cmake -GNinja -B "$out/old" -S "$here/host" -DBOARD=nrf52_bsim -DOLD=1 $ZEPHYR_EXTRA
[ -f "$out/pad/build.ninja" ] || cmake -GNinja -B "$out/pad" -S "$here/pad" -DBOARD=nrf52_bsim -DEXTRA_CONF_FILE="$out/air.conf" -DPROGRAM="$src" $ZEPHYR_EXTRA
ninja -C "$out/host"
ninja -C "$out/phone"
ninja -C "$out/old"
ninja -C "$out/pad"
