"""Temporary: what each item downloads (bytes received on the network cards) and takes on the disk, installed one after the other."""
import json, os, subprocess, sys, shutil, time
def received():
    if os.name == "nt":
        o = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-NetAdapterStatistics | Measure-Object ReceivedBytes -Sum).Sum"], capture_output=True, text=True).stdout
        return int(o.strip() or 0)
    return sum(int(l.split(":")[1].split()[0]) for l in open("/proc/net/dev") if ":" in l and not l.strip().startswith("lo"))
import install as I
d = I.Dependencies(json.load(open("dependencies.json", encoding="utf-8")), I.system_names(), dict(os.environ))
for i in d.chosen(["all"], sys.argv[1:]):
    a, f, t = received(), shutil.disk_usage(".").free, time.time()
    r = subprocess.run([sys.executable, "install.py", "--yes", i["name"]], capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(f"MEASURED {i['group']:12} {i['name']:16} {(received()-a)/1e6:8.1f} MB down {(f-shutil.disk_usage('.').free)/1e6:9.1f} MB disk {time.time()-t:5.0f} s code {r.returncode} {'(was there)' if 'Nothing to install' in r.stdout else ''}", flush=True)
