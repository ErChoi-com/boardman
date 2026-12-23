export HOME=/tmp/h; mkdir -p $HOME; cd /s/sense
kicad-cli pcb export pdf --mode-single --drill-shape-opt 2 -l B.Cu,F.Cu,F.SilkS,Edge.Cuts -o /s/sense_cu.pdf sensenode.kicad_pcb | tail -1
timeout 90 kicad-cli pcb render --side top -w 1600 -h 1100 --quality basic --rotate "-40,0,20" -o /s/gamepad_new.png /g/gamepad.kicad_pcb | tail -1
