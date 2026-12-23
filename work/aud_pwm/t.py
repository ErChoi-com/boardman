import ast,sys,random,os,importlib.util
sys.path.insert(0,sys.path[0]); import fz
S=fz.load(sys.argv[1]).Stepper
rev=sys.argv[2]
src=open(f"{fz.H}/{rev}").read()
fn=[n for n in ast.parse(src).body if getattr(n,"name","")=="test_a_pwm_started_mid_run_is_simulated_edge_for_edge"][0]
def for_all(case,check,seeds,template):
    bad=[]
    for s in seeds:
        c=case(random.Random(f"{template}-{s}") if len(sys.argv)>3 else random.Random(s))
        try: check(c)
        except AssertionError as e: bad.append((s,str(e)[:90]))
    print(sys.argv[1:],"cases",len(seeds),"failed",len(bad),bad[:4])
ns=dict(Stepper=S,for_all=for_all); exec(compile(ast.Module([fn],[]),"t","exec"),ns); ns[fn.name]()
