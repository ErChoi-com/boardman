"""Print each Renode run's inputs' limit and CPU seconds (children of this process)."""
import resource, time
import kicad_mcp  # noqa
from kicad_mcp import firmware as F
F.RENODE_START_S *= 10; F.WALL_PER_VIRTUAL *= 10
from kicad_mcp import fw_props as FP
real = FP.renode_run
def timed(*a, **k):
    c0 = resource.getrusage(resource.RUSAGE_CHILDREN); t = time.time()
    try: return real(*a, **k)
    finally:
        c = resource.getrusage(resource.RUSAGE_CHILDREN)
        open("/x/cpu.txt", "a").write(f"wall {time.time()-t:.0f} cpu {c.ru_utime-c0.ru_utime+c.ru_stime-c0.ru_stime:.0f}\n")
FP.renode_run = timed
