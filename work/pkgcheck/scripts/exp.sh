D=/usr/share/kicad/demos
cp -r $D/openair-max $D/tiny_tapeout $D/video $D/stickhub /w/exp/ 2>/dev/null
cp -r /w/th /w/exp/th
cd /w/exp
for b in th/thnode openair-max/One-Air-Max tiny_tapeout/tinytapeout-demo; do
 o=/w/exp/out-$(basename $b); mkdir -p $o/g
 t0=$(date +%s)
 kicad-cli pcb export ipcd356 -o $o/n.d356 $b.kicad_pcb
 kicad-cli pcb export stats --format json -o $o/stats.json $b.kicad_pcb
 kicad-cli pcb export pos --format csv --units mm -o $o/pos.csv $b.kicad_pcb
 kicad-cli pcb export gerbers --check-zones -o $o/g/ $b.kicad_pcb
 kicad-cli pcb export drill --excellon-separate-th -o $o/g/ $b.kicad_pcb
 kicad-cli sch export netlist --format kicadxml -o $o/net.xml $b.kicad_sch
 kicad-cli sch export bom --fields 'Reference,Value,Footprint,LCSC,${DNP}' -o $o/bom.csv $b.kicad_sch
 echo "$b $(( $(date +%s)-t0 )) s"; ls -la $o $o/g
done
chmod -R a+rwX /w
