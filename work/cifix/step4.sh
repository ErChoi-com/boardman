kicad-cli version
"$PY" -c "import pcbnew; v = pcbnew.Version(); print(v); assert v.startswith('10.')"
