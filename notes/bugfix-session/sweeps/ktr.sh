#!/bin/bash
src=$1; shift
exec docker run --rm --user root -e RENODE=/s/renode/x/renode_1.17.1-portable/renode -e KICAD_MCP_ELF_DIR=/s/elf/z -v "$src":/src:ro -v /tmp/claude-0/s/223816226461/scratchpad:/s kt bash -c 'cp -r /src /w && cd /w && '"$*"
