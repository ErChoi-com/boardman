"""pytest plugin: per test its phases and the time its child programs took, to $MEASURE_OUT."""
import hashlib, json, os, re, subprocess, time
from pathlib import Path
import pytest
cur = {}
def label(a):
    a = [str(x) for x in (a if isinstance(a, (list, tuple)) else [a])]
    n = Path(a[0]).name.lower()
    if n.startswith("python"):
        for x in a[1:]:
            if x.endswith(".py"): return "py:" + Path(x).name
            if x == "-c": return "py:-c " + re.sub(r"\s+", " ", a[a.index("-c") + 1])[:60]
            if x == "-m": return "py:-m " + a[a.index("-m") + 1]
    if n.startswith("kicad-cli"): return "kicad-cli " + " ".join(a[1:3])
    return n
P = subprocess.Popen; init = P.__init__; done = P._handle_exitstatus
def pinit(self, args, *k, **kw):
    self._t0 = time.perf_counter(); self._lab = label(args); self._key = None
    if "kicad-cli" in self._lab:
        h = hashlib.sha1()
        for x in map(str, args):
            p = Path(x)
            h.update(p.read_bytes() if p.is_file() else re.sub(r"/tmp/\S*", "", x).encode())
        self._key = h.hexdigest()
    init(self, args, *k, **kw)
def pdone(self, *a, **k):
    r = done(self, *a, **k)
    if getattr(self, "_t0", None) and self.returncode is not None:
        cur.setdefault("children", []).append((self._lab, round(time.perf_counter() - self._t0, 3), self._key)); self._t0 = None
    return r
P.__init__ = pinit; P._handle_exitstatus = pdone
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item):
    cur.clear(); cur.update(id=item.nodeid, phases={}); t = time.perf_counter()
    yield
    cur["total"] = round(time.perf_counter() - t, 3)
    with open(os.environ["MEASURE_OUT"], "a") as f: f.write(json.dumps(cur) + "\n")
def pytest_runtest_logreport(report):
    cur["phases"][report.when] = round(report.duration, 3)
    if report.when == "call" or report.outcome != "passed": cur["outcome"] = report.outcome
