#!/bin/sh
# look.sh <log file> <tool> <args...>: run one look-up tool (rmfind, bitpage, svd_list) and log the call.
# The log's line count is the recipe's count of look-ups.
log="$1"; tool="$2"; shift 2
printf '%s\t%s\n' "$tool" "$*" >> "$log"
exec python3 -I "$(dirname "$0")/$tool.py" "$@"
