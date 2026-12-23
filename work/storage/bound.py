import ast,re,sys
from pathlib import Path
s=open(sys.argv[1]+'/tests/test_storage.py').read(); ns={'ast':ast,'re':re,'Path':Path}
exec(s[s.index('DIRECT_WRITERS = {'):s.index('def test_direct_writes_only')],ns)
root=Path(sys.argv[1]+'/kicad_mcp'); now={p.relative_to(root).as_posix():ns['_direct_writes'](p.read_text()) for p in root.rglob('*.py') if not p.relative_to(root).parts[0].startswith(('_copper','_mixelpixx','legacy')) and p.name!='storage.py'}
print({k:(ns['DIRECT_WRITERS'].get(k,0),n) for k,n in now.items() if n!=ns['DIRECT_WRITERS'].get(k,0)})
