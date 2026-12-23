sudo add-apt-repository -y ppa:kicad/kicad-10.0-releases
sudo apt-get update
sudo apt-get install -y --no-install-recommends kicad kicad-symbols kicad-footprints kicad-templates \
  kicad-demos kicad-packages3d ngspice libngspice0 gcc-arm-none-eabi libnewlib-arm-none-eabi
df -h /
# pcbnew is built for the system Python, so the venv sees system site-packages
/usr/bin/python3 -m venv --system-site-packages .venv
echo "PY=$PWD/.venv/bin/python" >> "$GITHUB_ENV"
# main's defaults are Windows paths; APPDATA makes app.py land on KiCad's own config folder
echo "KICAD_BIN=/usr/bin" >> "$GITHUB_ENV"
echo "APPDATA=$HOME/.config" >> "$GITHUB_ENV"
echo "KICAD10_3DMODEL_DIR=/usr/share/kicad/3dmodels" >> "$GITHUB_ENV"
