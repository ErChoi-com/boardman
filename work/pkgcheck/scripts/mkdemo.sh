# mkdemo.sh DIR BOARD LAYERS : plain kicad-cli package in DIR/pkg
cd /w/exp/$1; rm -rf pkg; mkdir -p pkg/gerbers
kicad-cli pcb export gerbers -l "$3,F.Mask,B.Mask,F.Paste,B.Paste,F.SilkS,B.SilkS,Edge.Cuts" -o pkg/gerbers/ $2.kicad_pcb
kicad-cli pcb export drill --excellon-separate-th -o pkg/gerbers/ $2.kicad_pcb
kicad-cli pcb export pos --format csv --units mm --exclude-dnp -o pkg/pos.csv $2.kicad_pcb
kicad-cli sch export bom --exclude-dnp --fields 'Reference,Value,Footprint,LCSC,QUANTITY' --group-by Value,Footprint,LCSC --labels 'Refs,Value,Footprint,LCSC,Qty' -o pkg/bom.csv $2.kicad_sch
(cd pkg/gerbers; python3 -m zipfile -c ../$2.zip *)
