import sys, asyncio; sys.path[:0]=['/repo','/repo/tests']
import kicad_mcp
from kicad_mcp import app
from kicad_mcp.app import mcp
print('simulate' in app._ALL, [t.name for t in asyncio.run(mcp.list_tools()) if 'analog' in t.name or 'impedance' in t.name or 'simulate' in t.name])
print({f for f in app.FAMILIES if f=='simulate'})
for k in ('analog','register_table'):
    try: print(asyncio.run(mcp.call_tool('check',{k:{'schematic_path':'x.kicad_sch'}})))
    except Exception as e: print(k, type(e).__name__, str(e)[:300])
    try: print(str(kicad_mcp.tool_profiles.tool_help('check.'+k))[:100])
    except Exception as e: print(k, type(e).__name__, str(e)[:300])
