import sys; sys.path.insert(0,'tests')
import test_explore_pcb as TB, tempfile, pathlib, pcbnew
b=pcbnew.LoadBoard(TB._board(pathlib.Path(tempfile.mkdtemp()),'a'))
for p in b.GetPads(): print(p.GetNetname(),p.GetPosition().x/1e6,p.GetPosition().y/1e6, p.GetSizeX()/1e6)
