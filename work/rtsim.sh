mkdir -p /tmp/h; dpkg -i /w/tools/deb/*.deb >/tmp/dpkg.log 2>&1 || tail -3 /tmp/dpkg.log
SP=$(HOME=/tmp/h python3 -c "import site;print(site.getusersitepackages())"); mkdir -p $SP; echo /py > $SP/py.pth
. /w/env.sh
c=$(python3 -c "import pcbnew;print(pcbnew.SETTINGS_MANAGER.GetUserSettingsPath())" 2>/dev/null); mkdir -p $c; cp /usr/share/kicad/template/{fp,sym}-lib-table $c/
which arm-none-eabi-gcc avr-gcc node; cp -r /repo /tmp/r; cd /tmp/r; timeout 1500 python3 -m pytest "$@" -q -rs -p no:cacheprovider --timeout=600 --durations=3 2>&1 | grep -vi "swig\|importlib"
