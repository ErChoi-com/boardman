tpl=$( [ "$RUNNER_OS" = Windows ] && echo "/c/Program Files/KiCad/10.0/share/kicad/template" || echo /usr/share/kicad/template )
cfg=$("$PY" -c "import pcbnew; print(pcbnew.SETTINGS_MANAGER.GetUserSettingsPath())")
[ "$RUNNER_OS" = Windows ] && cfg=$(cygpath -u "$cfg")
mkdir -p "$cfg"
for t in fp-lib-table sym-lib-table; do cp "$tpl/$t" "$cfg/"; done
