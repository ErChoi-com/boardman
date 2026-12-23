# shot.sh name [board]  : F and B views via kicad-cli directly
P=/tmp/claude-0/s/507577342354/scratchpad/partner; B=${2:-/work/th/thnode.kicad_pcb}
docker exec partner-mcp sh -c "kicad-cli pcb export pdf --mode-single -o /io/$1_f.pdf -l F.Cu,F.Mask,F.SilkS,Edge.Cuts,F.CrtYd $B; kicad-cli pcb export pdf --mode-single -o /io/$1_b.pdf -l B.Cu,B.SilkS,Edge.Cuts $B" | grep -i error
for s in f b; do pdftoppm -r 600 -png -singlefile $P/io/$1_$s.pdf $P/img/$1_$s; done; ls -la $P/img/$1*
