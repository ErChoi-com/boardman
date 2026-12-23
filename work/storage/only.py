import sys,runpy,importlib
sys.path[:0]=['/repo','/repo/tests']; import run_tests
m=importlib.import_module(sys.argv[1]); want=sys.argv[2].split(','); bad=0
for n,f in sorted(vars(m).items()):
    if n.startswith('test_') and any(w in n for w in want):
        ok,msg=run_tests.run_one(f); bad+=not ok; print('PASS' if ok else 'FAIL',n); print('' if ok else '\n'.join(msg.splitlines()[-9:]))
sys.exit(bad)
