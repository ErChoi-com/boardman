c(){ rm -rf /tmp/b; cp -r /repo/examples/gamepad-two-stick/board /tmp/b; cd /tmp/b; "$@" >/tmp/o 2>&1; echo "rc=$? $1 $2 $3 $4 $5: $(find . -newer /tmp/mark -type f | tr '\n' ' ')"; }
touch /tmp/mark; 
c kicad-cli sch export netlist --format spice -o /tmp/n gamepad.kicad_sch
c kicad-cli sch export netlist --format kicadxml -o /tmp/n gamepad.kicad_sch
c kicad-cli sch erc -o /tmp/n gamepad.kicad_sch
c kicad-cli pcb drc -o /tmp/n gamepad.kicad_pcb
c kicad-cli pcb export stl -f -o /tmp/n.stl gamepad.kicad_pcb
c python3 -c "import pcbnew; pcbnew.LoadBoard('/tmp/b/gamepad.kicad_pcb')"
c python3 -c "import pcbnew; b=pcbnew.LoadBoard('gamepad.kicad_pcb')"
