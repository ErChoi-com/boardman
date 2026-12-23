D=/usr/share/kicad/demos/video; O=/w/exp/videogood; rm -rf $O; mkdir -p $O/gerbers
kicad-cli pcb export gerbers --check-zones -l F.Cu,In1.Cu,In2.Cu,B.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.SilkS,B.SilkS,Edge.Cuts -o $O/gerbers/ $D/video.kicad_pcb >/dev/null
kicad-cli pcb export drill --excellon-separate-th -o $O/gerbers/ $D/video.kicad_pcb >/dev/null
kicad-cli pcb export pos --format csv --units mm --exclude-dnp -o $O/pos.csv $D/video.kicad_pcb >/dev/null
kicad-cli sch export bom --exclude-dnp --fields Reference,Value,Footprint,LCSC,QUANTITY --labels Refs,Value,Footprint,LCSC,Qty --group-by Value,Footprint -o $O/bom.csv $D/video.kicad_sch >/dev/null
echo "== video"; python3 -m cProfile -o /w/exp/v.prof /repo/tests/outside/check_package.py $O $D; echo rc=$?
python3 -c "import pstats;pstats.Stats('/w/exp/v.prof').sort_stats('tottime').print_stats(14)" | tail -22
echo "== nodex, gerbonara 1.5.0"; cat > /tmp/old.py <<'P'
import sys; sys.path.insert(0,'/w/g15'); sys.path.insert(0,'/repo/tests/outside')
import gerbonara, check_package as c; print(gerbonara.__file__)
sys.exit(c.main(['/w/good/nodex/fab/jlcpcb','/w/good/nodex']))
P
python3 /tmp/old.py | grep -v "not checked:"; echo "== partner"; python3 /repo/tests/outside/check_package.py $(ls -d /w/th/fab/jlcpcb 2>/dev/null || echo /w/th) /w/th | tail -3
echo "== sensenode"; cd /repo; python3 -m pytest -p no:cacheprovider tests/outside -q -k sensenode 2>&1 | tail -4
