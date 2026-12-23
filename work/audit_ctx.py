import sys,ast; sys.path.insert(0,'tests'); sys.path.insert(0,'.')
from quality import xref as X
from pathlib import Path
from collections import defaultdict
ctx=defaultdict(set)
class R(X._Reader):
    def visit(self,n):
        st=self.__dict__.setdefault('st',[]); st.append(n)
        try: return super().visit(n)
        finally: st.pop()
    def _touch(self,node,ref):
        n0=len(self.unit.calls); before=set(self.unit.calls)
        super()._touch(node,ref)
        if ref and len(ref)==2 and self.mod.name.startswith('tests.'):
            r=self.repo.follow(ref); st=self.st
            i=next((i for i in range(len(st)-1,-1,-1) if st[i] is node),len(st)-1)
            p=st[i-1] if i else None
            k='CALL' if isinstance(p,ast.Call) and p.func is node else type(p).__name__ if not isinstance(p,ast.Call) else 'ARG:'+ast.unparse(p.func)[:40]
            if isinstance(node,ast.Call): k='getattr'
            ctx[r].add((k,f"{self.mod.path.name}:{node.lineno}"))
    def _sink(self,k,name,node):
        b=set(self.unit.calls); r=super()._sink(k,name,node)
        for t in self.unit.calls-b: ctx[t].add(('CALL','sink'))
        for t in self.unit.calls: pass
        return r
    def _op(self,tool,op):
        super()._op(tool,op)
        if ref:=self.repo.ops[tool].get(op): ctx[ref].add(('CALL','op'))
X._Reader=R
r=X.report(Path('.').resolve())
P=X.__dict__
from quality.weak import TEMPLATES
lab=set(r.repo.tools.values())
for t in sorted(lab|r.repo.functions):
    if not r.tests.get(t): continue
    c=ctx[t]
    if not any(k=='CALL' or k.startswith('ARG:P.') for k,_ in c):
        print('tool' if t in lab else 'fn', r.label(t), sorted(c)[:5], len(r.tests[t]))
