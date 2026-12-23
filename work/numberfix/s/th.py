import numpy as np,time,sys
for n in (60,100,140,180,240,330,480):
    A=np.random.rand(n,n)+n*np.eye(n); b=np.ones(n); t=time.time()
    for _ in range(10): np.linalg.solve(A,b)
    print(n, round((time.time()-t)*100,2),'ms',end='; ')
print()
