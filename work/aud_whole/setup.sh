mkdir -p /tmp/h; SP=$(python3 -c "import site;print(site.getusersitepackages())"); mkdir -p $SP; echo /py > $SP/py.pth
c=$(python3 -c "import pcbnew;print(pcbnew.SETTINGS_MANAGER.GetUserSettingsPath())" 2>/dev/null); mkdir -p $c; cp /usr/share/kicad/template/{fp,sym}-lib-table $c/
