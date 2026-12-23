import sys; from unittest.mock import MagicMock
for m in ('wx','pcbnew'): sys.modules[m]=MagicMock()
sys.path[:0]=['/tmp/claude-0/s/507577342354/scratchpad/py313',sys.argv[1],sys.argv[1]+'/tests']; sys.dont_write_bytecode=True
import test_fw_props as T; from kicad_mcp import fw_props as F
sp=T._spec(); print(sp['buttons'][:3]); print({k:hex(v) for k,v in sp['ports'].items()}); print(sp['fields'][:4]); print(sp['fw'].get('host_sources'), sp['axes'][:1])
L=F.host_build(sp); h=F.Host(sp,L)
print('rest',h.tick(40).hex(), hex(L.tw_mock_get(sp['ports']['A']+0x10)) if 'A' in sp['ports'] else '')
h.pressed={sp['buttons'][0]['ref']}; h._pins(); print('pressed',h.tick(40).hex(), {p:hex(L.tw_mock_get(b+0x10)) for p,b in sp['ports'].items()})
