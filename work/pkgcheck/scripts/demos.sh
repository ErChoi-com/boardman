cd /usr/share/kicad/demos
for f in $(find . -name "*.kicad_pcb"); do
 n=$(grep -cE '^\s*\([0-9]+ "[^"]*\.Cu"' $f); fp=$(grep -c '^	(footprint' $f); sz=$(stat -c %s $f); echo "$n layers $fp fps $sz $f $(ls $(dirname $f)/*.kicad_sch 2>/dev/null|wc -l) dnp=$(grep -c ' dnp' $f) nt=$(grep -c net_tie_pad_groups $f) castel=$(grep -c castel $f)"
done
