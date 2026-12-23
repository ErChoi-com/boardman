import sys,tempfile; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app
import pcbnew
for content in (None,b'{"meta":{"filename":"t.kicad_prl","version":3}}'):
    d=Path(tempfile.mkdtemp()); b=project.create_project(str(d),'t')['board']; prl=d/'t.kicad_prl'; prl.unlink(missing_ok=True)
    if content: prl.write_bytes(content)
    x=app.load(b); s=x.GetVisibleLayers(); s.RemoveLayer(pcbnew.F_SilkS); x.SetVisibleLayers(s); print(app.save(x,b),content,prl.exists(),prl.exists() and prl.read_bytes()==content)
