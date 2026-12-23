import subprocess,shutil
S="/tmp/claude-0/s/593797101788/scratchpad"; W=S+"/mutb/cond"
M=[("conductors.py",'if p.get("dnp"))','if False)'),("conductors.py",'if m else []','if True else []'),("conductors.py",'kind.startswith("nettie")','kind == "x"'),
("conductors.py",'ohms or JOINT_OHMS','ohms or None'),("conductors.py",'"{n[:-1]}2" in end]','"{n[:-1]}2" in end][:1]'),("cosim.py","while (made := self._made(net))","while (made := net if net in self.ldos else None)"),
("cosim.py","if not self._made(i) and not self.one.get(i, {i}) & set(out):","if i not in out:"),("cosim.py","if any(ohms is None","if any(False"),("conductors.py",'kind.startswith("ferritebead")','kind == "x"'),
("firmware.py",'for m, _, _ in self.joins.get(n, []) if self.supply(m)]','for m, _, _ in self.joins.get(n, []) if self.supply(m) and n == net]')]
for f,a,b in M[5:]:
    shutil.rmtree(W,ignore_errors=True); shutil.copytree(S+"/wt",W,ignore=shutil.ignore_patterns(".git","__pycache__"))
    p=f"{W}/kicad_mcp/{f}"; s=open(p).read(); assert s.count(a)==1,(a,s.count(a)); open(p,"w").write(s.replace(a,b))
    r=[subprocess.run([S+"/k","python3","-m","pytest","-q","-p","no:cacheprovider",t],cwd=W,capture_output=True,text=True).stdout.strip().splitlines()[-1][:22] for t in ("tests/test_conductors.py","tests/test_cosim_rc.py")]
    print(a[:50],"|",*r,flush=True)
