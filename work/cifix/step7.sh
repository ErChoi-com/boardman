base=https://github.com/renode/renode/releases/download/v$RENODE_VERSION
mkdir -p "$RUNNER_TEMP/renode" && cd "$RUNNER_TEMP/renode"
if [ "$RUNNER_OS" = Windows ]; then
  curl -fsSL -o r.zip "$base/renode-$RENODE_VERSION.windows-portable.zip" && 7z x -y r.zip > /dev/null
  exe=$(find "$PWD" -name renode.exe | head -1)
else
  curl -fsSL "$base/renode-$RENODE_VERSION.linux-portable.tar.gz" | tar xz
  exe=$(find "$PWD" -maxdepth 2 -type f -name renode | head -1)
fi
test -n "$exe"
[ "$RUNNER_OS" = Windows ] && exe=$(cygpath -w "$exe")
echo "RENODE=$exe" >> "$GITHUB_ENV"
