mkdir -p /tmp/drcx /tmp/h2/.config/kicad/10.0; cd /tmp/drcx; cat > mk.py <<'E'
import sys; sys.path.insert(0,'/repo')
import kicad_mcp; from kicad_mcp.project import create_project; from kicad_mcp.board import *
b=create_project('/tmp/drcx','t')['board']; set_board_outline(b,100,100,50,40)
E
[ -f t.kicad_pcb ] || python3 mk.py 2>/dev/null
t(){ s=$(date +%s.%N); "$@" >/dev/null 2>&1; e=$(date +%s.%N); echo "$(echo "$e $s" | awk '{printf "%.1f",$1-$2}')s"; }
echo "empty board, global libraries:"; t kicad-cli pcb drc --format json -o o.json t.kicad_pcb; t kicad-cli pcb drc --format json -o o.json t.kicad_pcb
echo "same, no global libraries:"; echo '(fp_lib_table (version 7))' > /tmp/h2/.config/kicad/10.0/fp-lib-table;  echo '(sym_lib_table (version 7))' > /tmp/h2/.config/kicad/10.0/sym-lib-table
HOME=/tmp/h2 t kicad-cli pcb drc --format json -o o.json t.kicad_pcb; HOME=/tmp/h2 t kicad-cli pcb drc --format json -o o.json t.kicad_pcb
echo version: ; t kicad-cli version
