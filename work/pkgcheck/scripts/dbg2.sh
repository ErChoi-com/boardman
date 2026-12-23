D=/usr/share/kicad/demos
for b in multichannel/multichannel_mixer royalblue54L_feather/RoyalBlue54L-Feather; do cp -r $D/$(dirname $b) /tmp/x; kicad-cli pcb drc --schematic-parity --format json -o /tmp/r.json /tmp/x/$(basename $b).kicad_pcb >/dev/null 2>&1; echo "== $b"; python3 - <<'P'
import json,collections
r=json.load(open('/tmp/r.json')); v=r['violations']+r.get('schematic_parity',[])
print(collections.Counter(x['type'] for x in v), len(r['unconnected_items']))
for x in v:
    if x['type'] in('none',) or 'J6' in str(x) or 'J701' in str(x): print(x['type'],x['severity'],x['description'][:120],[i['description'][:50] for i in x['items']][:2])
P
rm -rf /tmp/x; done 2>&1 | cut -c1-300 | head -40
