mkdir -p /tmp/h/.config/kicad/10.0; for t in fp-lib-table sym-lib-table; do cp /usr/share/kicad/template/$t /tmp/h/.config/kicad/10.0/; done
export APPDATA=/tmp/h/.config KICAD_BIN=/usr/bin
mkdir -p /w/good
python3 /s/build.py "$@"; chmod -R a+rwX /w/good
