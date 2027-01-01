#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Builds the Zephyr firmware that the nRF models are tested with, from pinned commits.
#
#   build.sh [fetch] [apps] [tests] [collect] [check]      default: fetch apps tests collect
#
#   BT_WORK   workspace, 1.5 GB              (default ~/.cache/boardman-zephyr)
#   BT_OUT    where the .elf files go        (default $BT_WORK/out)
#   BT_VENV   Python >= 3.12 environment     (default $BT_WORK/venv, made if missing)
#   ONLY      regular expression on the names of the apps
#   JOBS      apps built at the same time   (default 3)
#
# Needs git, cmake >= 3.28, ninja, dtc, gperf, arm-none-eabi-gcc (built with Debian's 13.2.1). "check" runs the pairs on
# BabbleSim, Zephyr's own simulated nRF52833, and needs gcc -m32.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${BT_WORK:-$HOME/.cache/boardman-zephyr}; OUT=${BT_OUT:-$WORK/out}; VENV=${BT_VENV:-$WORK/venv}
WS=$WORK/ws; B=$WORK/b
TAG=v4.5.1
COMMIT=4e66dbffab0d56bca34990519c5d1cdcc98dcf36                # west.yml at this commit pins every module below
MODULES="hal_nordic cmsis_6 mbedtls tf-psa-crypto mldsa-native segger"
BSIM="bsim babblesim_base babblesim_ext_2G4_channel_NtNcable babblesim_ext_2G4_channel_multiatt babblesim_ext_2G4_device_WLAN_actmod
 babblesim_ext_2G4_device_burst_interferer babblesim_ext_2G4_device_playback babblesim_ext_2G4_libPhyComv1
 babblesim_ext_2G4_modem_BLE_simple babblesim_ext_2G4_modem_magic babblesim_ext_2G4_phy_v1 babblesim_ext_libCryptov1 nrf_hw_models"
export ZEPHYR_BASE=$WS/zephyr ZEPHYR_TOOLCHAIN_VARIANT=gnuarmemb GNUARMEMB_TOOLCHAIN_PATH=${GNUARMEMB_TOOLCHAIN_PATH:-/usr}
export PATH=$VENV/bin:$PATH
mkdir -p "$WS" "$B" "$OUT"

fetch() {
	[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
	[ -d "$WS/zephyr/.git" ] || git -c advice.detachedHead=false clone -q --depth 1 -b $TAG \
		https://github.com/zephyrproject-rtos/zephyr "$WS/zephyr"
	[ "$(git -C "$WS/zephyr" rev-parse HEAD)" = $COMMIT ] || { echo "Zephyr $TAG isn't $COMMIT any more"; exit 1; }
	pip install -q -r "$WS/zephyr/scripts/requirements-base.txt" -r "$WS/zephyr/scripts/requirements-build-test.txt" \
		-r "$WS/zephyr/scripts/requirements-run-test.txt"
	cd "$WS"
	[ -d .west ] || west init -l zephyr
	west update -n -o=--depth=1 $MODULES
}

# one NAME BOARD SOURCE FRAGMENTS [cmake arguments]; a fragment is conf/<x>.conf, or a file of the program itself
one() {
	local name=$1 board=$2 src=$3 frag=$4 conf= x; shift 4
	[[ $name =~ ${ONLY:-.} ]] || return 0
	[ -d "$src" ] || src=$ZEPHYR_BASE/samples/bluetooth/$src
	[[ $board = *bsim* || $src = */hci_uart ]] || frag="heap $frag"
	for x in $frag; do
		[ -f "$HERE/conf/$x.conf" ] && x=$HERE/conf/$x.conf || x=$src/$x
		conf="$conf;$x"
	done
	[[ " $frag " = *" report "* ]] && set -- "$@" "-DEXTRA_ZEPHYR_MODULES=$HERE/report"
	[[ $board = *bsim* ]] && set -- "$@" -DCONFIG_SIZE_OPTIMIZATIONS=y       # unoptimized, central_hr_coded doesn't link
	[[ $board = nrf54l* ]] && set -- "$@" -DSNIPPET=bt-ll-sw-split
	while [ "$(jobs -rp | wc -l)" -ge "${JOBS:-3}" ]; do wait -n || true; done
	make_one "$name" "$board" "$src" "${conf#;}" "$@" &
}
make_one() {
	local name=$1 board=$2 src=$3 conf=$4; shift 4
	rm -rf "$B/$name"
	if cmake -GNinja -B "$B/$name" -S "$src" -DBOARD="$board" "-DEXTRA_CONF_FILE=$conf" "$@" >"$B/$name.log" 2>&1 \
			&& ninja -C "$B/$name" >>"$B/$name.log" 2>&1; then
		echo "built $name"
	else
		echo "FAILED $name, see $B/$name.log"
	fi
}

# The pairs: suffix, fragments of the peripheral, fragments of the central
HR="_stock||
|report privacy|report privacy
_1m|report privacy phy1m|report privacy phy1m
_tifs_hw|report privacy tifs_hw|report privacy tifs_hw
_dle251|report privacy dle251|report privacy dle251 mtu
_coded|report privacy overlay-phy_coded.conf|report privacy overlay-phy_coded.conf"
PAD="|report settings privacy|report settings privacy
_accept|report settings noprivacy accept|report settings noprivacy accept
_swpriv|report settings privacy swpriv|report settings privacy swpriv
_dle251|report settings privacy dle251|report settings privacy dle251 mtu
_tifs_hw|report settings privacy tifs_hw|report settings privacy tifs_hw
_simple|report simple|report simple"

pairs() {                                                               # pairs PREFIX BOARD
	while IFS='|' read -r s p c; do
		one "$1peripheral_hr$s" "$2" peripheral_hr "$p"
		one "$1central_hr$s" "$2" central_hr "$c"
	done <<<"$HR"
	while IFS='|' read -r s p c; do
		one "$1pad$s" "$2" "$HERE/pad" "$p"
		one "$1host$s" "$2" "$HERE/central" "$c"
	done <<<"$PAD"
	one "$1mtu_peripheral" "$2" mtu_update/peripheral "report"
	one "$1mtu_central" "$2" mtu_update/central "report"
}

apps() {
	pairs "" nrf52840dk/nrf52840
	one pad_buttons nrf52840dk/nrf52840 "$HERE/pad" "report settings privacy buttons"
	one host_nimble nrf52840dk/nrf52840 "$HERE/central" "report settings privacy" "-DCONFIG_CENTRAL_PEER_NAME=\"NimBLE Gamepad\""
	one hid_host nrf52840dk/nrf52840 "$HERE/hid_host" "" "-DEXTRA_DTC_OVERLAY_FILE=$HERE/hid_host/fast.overlay"
	one hci_uart nrf52840dk/nrf52840 hci_uart ""
	one hci_uart0_noflow nrf52840dk/nrf52840 hci_uart "" "-DEXTRA_DTC_OVERLAY_FILE=$HERE/conf/uart0_1m.overlay"
	one hci_uart1_noflow nrf52840dk/nrf52840 hci_uart "" "-DEXTRA_DTC_OVERLAY_FILE=$HERE/conf/uart1_1m.overlay"
	pairs nrf52833_ nrf52833dk/nrf52833
	pairs nrf54l15_ nrf54l15dk/nrf54l15/cpuapp
	wait
}

tests() {                                                               # Zephyr's own test programs, built as Zephyr does
	local plain=() crypto=() x
	while read -r x _; do
		case $x in ""|\#*) ;; crypto.*|bluetooth.*) crypto+=(-s "$x");; *) plain+=(-s "$x");; esac
	done <"$HERE/tests.txt"
	some twister "${plain[@]}"
	some twister-crypto "${crypto[@]}" -x=CONFIG_COMMON_LIBC_MALLOC_ARENA_SIZE=8192  # see conf/heap.conf
}
some() {
	local o=$B/$1; shift
	rm -rf "$o"
	python "$ZEPHYR_BASE/scripts/twister" -p nrf52840dk/nrf52840 -T "$ZEPHYR_BASE/tests" "$@" --build-only -W -j "$(nproc)" -O "$o" ||
		echo "twister reports a failure; see $o/twister.log"
}

collect() {
	local e n f
	for e in "$B"/*/zephyr/zephyr.elf; do
		n=$(basename "$(dirname "$(dirname "$e")")"); [[ $n = sim_* ]] || cp "$e" "$OUT/$n.elf"
	done
	mkdir -p "$OUT/tests"
	while read -r n _; do
		[[ -n $n && $n != \#* ]] || continue
		e=$(find "$B"/twister* -path "*/$n/*zephyr/zephyr.elf" 2>/dev/null | head -1)
		if [ -n "$e" ]; then cp "$e" "$OUT/tests/$n.elf"; else echo "no program for $n"; fi
	done <"$HERE/tests.txt"
	for f in "$OUT"/*.elf "$OUT"/tests/*.elf; do
		[ "$(stat -c %s "$f")" -le 5000000 ] || arm-none-eabi-objcopy --strip-debug "$f"
	done
	(cd "$OUT" && sha256sum -- *.elf tests/*.elf >sha256.txt && arm-none-eabi-size -- *.elf tests/*.elf >sizes.txt)
}

check() {                                                               # the same pairs on BabbleSim; logs in $OUT/babblesim
	cd "$WS"; west config manifest.group-filter -- +babblesim; west update -n -o=--depth=1 $BSIM
	make -C tools/bsim everything -j "$(nproc)" >"$B/bsim.log" 2>&1
	export BSIM_OUT_PATH=$WS/tools/bsim BSIM_COMPONENTS_PATH=$WS/tools/bsim/components ZEPHYR_TOOLCHAIN_VARIANT=host
	pairs sim_ nrf52_bsim; wait
	mkdir -p "$OUT/babblesim"; cd tools/bsim/bin
	local p c s r=s$$
	for p in "$B"/sim_{peripheral_hr,pad,mtu_peripheral}*/zephyr/zephyr.exe; do
		s=$(basename "$(dirname "$(dirname "$p")")"); s=${s#sim_}
		c=${s/#peripheral_hr/central_hr}; c=${c/#pad/host}; c=${c/#mtu_peripheral/mtu_central}
		[ -x "$B/sim_$c/zephyr/zephyr.exe" ] || continue
		"$p" -s="$r$s" -d=0 -flash="$B/$s.flash" -flash_rm >"$OUT/babblesim/$s.txt" 2>&1 &
		"$B/sim_$c/zephyr/zephyr.exe" -s="$r$s" -d=1 -flash="$B/$c.flash" -flash_rm >"$OUT/babblesim/$c.txt" 2>&1 &
		./bs_2G4_phy_v1 -s="$r$s" -D=2 -sim_length=30e6 >/dev/null 2>&1
		wait
		echo "$s: $(grep -c "LINK.*connected as" "$OUT/babblesim/$s.txt") connection(s)," \
			"$(grep -c "NOTIFICATION\|HOST.*report [0-9]*:" "$OUT/babblesim/$c.txt") notifications"
	done
}

[ $# -gt 0 ] || set -- fetch apps tests collect
for step; do "$step"; done
