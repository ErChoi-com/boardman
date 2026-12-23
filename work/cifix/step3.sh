mkdir -p "$RUNNER_TEMP/armgcc" && cd "$RUNNER_TEMP/armgcc"
curl -fsSL --retry 3 -o a.zip "https://developer.arm.com/-/media/Files/downloads/gnu/$ARM_GCC_VERSION/binrel/arm-gnu-toolchain-$ARM_GCC_VERSION-mingw-w64-i686-arm-none-eabi.zip"
echo "$ARM_GCC_WINDOWS_SHA256  a.zip" | sha256sum -c
7z x -y a.zip > /dev/null
exe=$(find "$PWD" -name arm-none-eabi-gcc.exe | head -1)
test -n "$exe"
cygpath -w "$(dirname "$exe")" >> "$GITHUB_PATH"
