choco install kicad -y --no-progress
bin="/c/Program Files/KiCad/10.0/bin"
echo "PY=$bin/python.exe" >> "$GITHUB_ENV"
# a Windows path: bash also finds programs in /c/..., but Python and other Windows programs don't
cygpath -w "$bin" >> "$GITHUB_PATH"
