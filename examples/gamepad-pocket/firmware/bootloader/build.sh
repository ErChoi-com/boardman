#!/bin/sh
# build.sh <clone of Adafruit_nRF52_Bootloader, with submodules> <build folder>
# Gives <build folder>/pocket_pad_bootloader-*_nosd.hex: the file for the very first programming through the 5-pin header.
set -e
here=$(cd "$(dirname "$0")" && pwd)
to="$1/src/boards/pocket_pad"
mkdir -p "$to"
cp "$here/board.h" "$here/board.cmake" "$1/src/boards/mikoto/pinconfig.c" "$to/"
python3 -B - "$here/../../design/pins.py" > "$to/pocket_pins.h" <<'P'
import runpy, sys
p = runpy.run_path(sys.argv[1])
port, pin = p["PADS"][next(k for k, n in p["NETS"].items() if n == "LED")][1:].split(".")
print(f"#define LED_PRIMARY_PIN PINNUM({int(port)}, {int(pin)})")
P
cmake -S "$1" -B "$2" -G Ninja -DBOARD=pocket_pad
ninja -C "$2"
ls -l "$2"/*nosd*
