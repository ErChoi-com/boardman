import ast,sys
from pathlib import Path
for p in sorted(Path('kicad_mcp').rglob('*.py')):
    t=p.read_text(encoding='utf-8')
    for c in ast.walk(ast.parse(t)):
        if isinstance(c,ast.Call) and isinstance(c.func,ast.Attribute) and c.func.attr in('sub','subn','expand'):
            v=c.func.value; isre=isinstance(v,ast.Name) and v.id=='re'
            a=c.args[1 if isre else 0] if len(c.args)>(1 if isre else 0) else None
            if a is None or isinstance(a,(ast.Constant,ast.Lambda)): continue
            print(f'{p}:{c.lineno}: {ast.unparse(a)[:130]}')
