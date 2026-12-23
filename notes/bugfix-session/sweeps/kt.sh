#!/bin/bash
# kt.sh <src dir> <cmd...>: run in the KiCad image, source mounted read-only copy at /w
src=$1; shift
exec docker run --rm --user root -v "$src":/src:ro -v /tmp/claude-0/s/223816226461/scratchpad:/s kt bash -c 'cp -r /src /w && cd /w && '"$*"
