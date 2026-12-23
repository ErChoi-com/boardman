import json,collections
d=json.load(open("/tmp/o.json")); v=[x for s in d["sheets"] for x in s["violations"]]
print(len(v), collections.Counter(x["type"] for x in v))
