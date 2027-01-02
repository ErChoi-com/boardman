#!/bin/sh
# Tests of everything that needs no hardware. The program goes to a temporary folder.
set -e
here=$(dirname "$0")
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
gcc -std=gnu11 -O1 -Wall -Wextra -fsanitize=undefined -o "$out/t" "$here/test_logic.c" "$here/../src/logic.c" "$here/../src/report.c" -lm
"$out/t"
gcc -std=gnu11 -O1 -Wall -Wextra -Wno-unused-parameter -Wno-sign-compare -fsanitize=undefined -I "$here/fake" -o "$out/m" "$here/test_main.c" "$here/../src/logic.c" "$here/../src/report.c" -lm
"$out/m"
