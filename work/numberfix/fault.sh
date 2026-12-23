mkdir -p /tmp/h2/.config/kicad/10.0; cp /usr/share/kicad/template/*lib-table /tmp/h2/.config/kicad/10.0/
cd /n/snap/f1 && HOME=/tmp/h2 XDG_CONFIG_HOME=/tmp/h2/.config KICAD_CONFIG_HOME=/tmp/h2/.config/kicad KICAD10_FOOTPRINT_DIR=/usr/share/kicad/footprints python3 -m pytest -q -p no:cacheprovider tests/test_validation_faults.py
