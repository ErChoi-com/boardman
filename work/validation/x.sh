#!/bin/sh
exec docker exec -e KICAD_BIN=/usr/bin -e APPDATA=/tmp/h/.config validation-kicad timeout ${TMO:-1500} python3 "$@"
