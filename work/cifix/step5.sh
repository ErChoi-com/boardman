"$PY" -c "import shutil, sys; gone = [t for t in ('kicad-cli', 'arm-none-eabi-gcc') if not shutil.which(t)]; sys.exit(f'not on PATH for Python: {gone}' if gone else 0)"
arm-none-eabi-gcc --version
