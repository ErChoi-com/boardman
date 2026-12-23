import sys; sys.dont_write_bytecode=True
sys.path.insert(0,'/home/user/erchoi-com/discordbot/scripts')
from pathlib import Path
from collections import Counter
from quality.config import Config
from quality.runner import RunContext
from quality.sources import SourceCache, list_files
from quality.checks import hygiene, flow, concurrency, design
import inspect
root=Path.cwd()
cfg=Config(root=root,baseline=root/'x.json',python_roots=('kicad_mcp','modelgen','partscore','server.py','tests'),test_roots=('tests',),design_roots=('kicad_mcp',))
files=list_files(root); files=files if isinstance(files,list) else list(files)
src=SourceCache(root)
ctx=RunContext(cfg,files,src)
for m in (hygiene,flow,concurrency,design):
    fs=m.run(ctx)
    print(m.__name__,Counter(f.rule for f in fs))
    for f in fs:
        if f.rule not in('QD001','QD002','QH007','QD003') : print('  ',f.rule,f.path,f.line,f.message[:140])
    print([f'{f.path}:{f.line}' for f in fs if f.rule=='QH007'][:60])
