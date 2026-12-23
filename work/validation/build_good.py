import sys,shutil,traceback
sys.path[:0]=['/repo','/repo/tests']
import test_board_e2e as T
import inspect
names=[n for n,_ in inspect.getmembers(T,inspect.isfunction) if n.startswith('test_')]
print(names)
for n in names:
    if any(n.startswith('test_'+k) for k in('01','02','03','04','05','06','07_','10_')):
        try: getattr(T,n)(); print('PASS',n,flush=True); shutil.copytree(T._ROOT,'/v/good',dirs_exist_ok=True)
        except Exception as e: print('FAIL',n,str(e)[:1500],flush=True)
pass
