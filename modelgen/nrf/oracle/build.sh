#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Fetch BabbleSim, its nRF models, nrfx and Zephyr's native simulator at pinned commits, build them, and link the harness.
# Needs (Ubuntu): git make gcc gcc-multilib python3. Usage: build.sh [work directory, default ./_work]
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=$(mkdir -p "${1:-$HERE/_work}" && cd "${1:-$HERE/_work}" && pwd)
C=$WORK/bsim/components
get() { # directory, repository, commit
  if [ "$(git -C "$1" rev-parse HEAD 2>/dev/null || true)" != "$3" ] || [ "$(git -C "$1" rev-parse --show-toplevel 2>/dev/null)" != "$1" ]; then
    mkdir -p "$1"; git -C "$1" init -q
    git -C "$1" fetch -q --depth 1 --filter=blob:none "https://github.com/$2" "$3"
    if [ -n "${4:-}" ]; then git -C "$1" sparse-checkout set "$4"; fi
    git -C "$1" checkout -q FETCH_HEAD
  fi
}
get "$C" BabbleSim/base b40fdb2f98409a3c3b596f1595e50e39b78491d9
get "$C/ext_2G4_libPhyComv1" BabbleSim/ext_2G4_libPhyComv1 c8e8089a0a67c4da4bfc74ab348d6888fac81962
get "$C/ext_2G4_phy_v1" BabbleSim/ext_2G4_phy_v1 b0e49ae3dd4d6d0f2286fd1392cee1b5206f5bbc
get "$C/ext_2G4_channel_NtNcable" BabbleSim/ext_2G4_channel_NtNcable 20a38c997f507b0aa53817aab3d73a462fff7af1
get "$C/ext_2G4_modem_magic" BabbleSim/ext_2G4_modem_magic d8281acb634895c8a769489c27146bdfe1a54938
get "$C/ext_libCryptov1" BabbleSim/ext_libCryptov1 da246018ebe031e4fe4a8228187fb459e9f3b2fa
get "$WORK/hw_models" BabbleSim/ext_nRF_hw_models 8cde974ad7f0ee24113f887cc868a06131840122
get "$WORK/nrfx" NordicSemiconductor/nrfx 5822caf07442042310103c391dd91cbcaaaa1beb
get "$WORK/zephyr" zephyrproject-rtos/zephyr 6ca1ee107bf289064886aa2d860a6130a0674969 scripts/native_simulator

export BSIM_OUT_PATH=$WORK/bsim BSIM_COMPONENTS_PATH=$C NRFX_BASE=$WORK/nrfx NATIVE_SIM_PATH=$WORK/zephyr/scripts/native_simulator
export BSIM_BASE_PATH=$C BSIM_BUILD_FAIL_ASAP=1
make -s -C "$WORK/bsim" -f components/common/Makefile \
  libUtilv1 libPhyComv1 libRandv2 ext_2G4_libPhyComv1 ext_2G4_phy_v1 ext_2G4_channel_NtNcable ext_2G4_modem_magic ext_libCryptov1
mkdir -p "$WORK/out/hw"
COMPONENT_OUTPUT_DIR=$WORK/out/hw make -s -j"$(nproc)" -C "$WORK/hw_models" -f 52833.mk CC=gcc EXTRA_CC_FLAGS="-fshort-enums -w" install

# Event names come from the models' own list, so the log uses Nordic's names.
python3 -I - "$WORK/hw_models/src/HW_models/NRF_PPI.h" > "$WORK/out/event_names.inc" <<'PY'
import re, sys
body = re.search(r"typedef enum \{(.*?)\} ppi_event_types_t", open(sys.argv[1]).read(), re.S).group(1)
body = re.sub(r"/\*.*?\*/", "", re.sub(r"//.*", "", body), flags=re.S)
for n in re.findall(r"\w+", body):
    if n != "NUMBER_PPI_EVENTS": print(f'[{n}] = "{n}",')
PY
M=$WORK/hw_models/src; L=$WORK/bsim/lib; N=$NATIVE_SIM_PATH/common
CF="-m32 -std=gnu11 -g -O1 -Wall -Wextra -Wno-unused-parameter -Wno-missing-field-initializers -fshort-enums -fno-pie -fno-pic -D_XOPEN_SOURCE=700 -DNSI_N_CPUS=1
 -DNRF52833 -DNRF52833_XXAA -I$WORK/out -I$N/src/include -I$N/src -I$C/libUtilv1/src -I$C/libPhyComv1/src -I$C/libRandv2/src
 -I$C/ext_2G4_libPhyComv1/src -I$M/nrfx/mdk_replacements -I$M/HW_models -I$M/nrfx_config -I$M/nrfx/nrfx_replacements
 -I$NRFX_BASE -I$NRFX_BASE/bsp/stable -I$NRFX_BASE/bsp/stable/mdk"
gcc -x c -E -P "$N/other/linker_script.pre.ld" -o "$WORK/out/nsi.ld"
OBJS=
for f in "$N"/src/*.c "$HERE"/oracle.c; do
  o=$WORK/out/$(basename "$f" .c).o; gcc $CF $([ "$f" = "$HERE/oracle.c" ] || echo -w) -c "$f" -o "$o"; OBJS="$OBJS $o"
done
gcc -m32 -no-pie -Wl,--gc-sections -o "$WORK/bsim/bin/oracle" $OBJS -Wl,--wrap=nrf_ppi_event -Wl,--whole-archive "$L/libnRF_hw_models.NRF52833.32.a" \
  -Wl,--no-whole-archive "$L/libUtilv1.32.a" "$L/libPhyComv1.32.a" "$L/lib2G4PhyComv1.32.a" "$L/libRandv2.32.a" \
  -T "$WORK/out/nsi.ld" -ldl -lm -pthread
echo "built $WORK/bsim/bin/oracle"
