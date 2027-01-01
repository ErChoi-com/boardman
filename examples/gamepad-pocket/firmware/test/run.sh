#!/bin/sh
# Tests of everything that needs no hardware. The program goes to a temporary folder.
set -e
here=$(dirname "$0")
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
gcc -std=gnu11 -O1 -Wall -Wextra -fsanitize=undefined -o "$out/t" "$here/test_logic.c" "$here/../src/logic.c" "$here/../src/report.c" -lm
"$out/t"
