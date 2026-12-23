import sys; exec(open(sys.argv[2]).read().split("sp=T._spec()")[0])
o=T._spec
def spec():
    s=o(); s['ports']={p:0x48000000+0x400*i for i,p in enumerate('ABCDEF')}; return s
T._spec=spec
from pathlib import Path; import tempfile
r,_=F.logic_layer(spec(),None,seeds=range(30)); print([(x['name'][:50],x['passed'],(x.get('failure') or '')[:200]) for x in r])
T.test_logic_layer_catches_each_planted_mistake(tempfile.mkdtemp()); print('planted mistakes: all caught')
