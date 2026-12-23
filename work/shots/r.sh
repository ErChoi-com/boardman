export HOME=/tmp/h; mkdir -p /tmp/h/.config/kicad/10.0; cp /usr/share/kicad/template/*-lib-table /tmp/h/.config/kicad/10.0/; cp -r /s/sense /tmp/x; cd /tmp/x
kicad-cli sch export pdf -o /s/sense_sch.pdf sensenode.kicad_sch | tail -1
kicad-cli pcb export pdf --mode-single --drill-shape-opt 2 -l F.Cu,F.Mask,F.SilkS,Edge.Cuts -o /s/sense_pcb.pdf sensenode.kicad_pcb | tail -1
timeout 60 kicad-cli pcb render --side top -w 1600 -h 1200 --quality basic -o /s/sense_3d.png sensenode.kicad_pcb | tail -2
