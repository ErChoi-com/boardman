import sys, glob, os
import yaml
base = "/home/user/embassy-rs/stm32-data/data/registers"
want = set(sys.argv[1].split(","))
for f in sorted(glob.glob(base + "/adc_*.yaml")) + sorted(glob.glob(base + "/adccommon_*.yaml")):
    name = os.path.basename(f)
    d = yaml.safe_load(open(f))
    out = []
    for k, v in d.items():
        if not k.startswith("fieldset/"): continue
        for fld in (v or {}).get("fields", []):
            if fld.get("name") in want:
                out.append(f"{k[9:]}.{fld['name']}@{fld.get('bit_offset')}+{fld.get('bit_size')}")
    print(name, " ".join(sorted(out)))
