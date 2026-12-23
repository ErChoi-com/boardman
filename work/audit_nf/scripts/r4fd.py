src=open('/a/scripts/fd2.py').read().split("print('control")[0]; exec(src)

def P(w,s,o,bt):
    h=1.53;c=[(-s/2-w,-s/2,h,h+t,1),(s/2,s/2+w,h,h+t,-1)]
    if o: c+=[(s/2+w+o,19,h,h+t,0),(-19,-s/2-w-o,h,h+t,0)]
    if bt: c+=[(-s/2+bt,s/2-bt,h,h+t,0)]
    return 4*Z(c,h,4.5,20,18)
for w,s in((1.2,3),(.8,3),(2.9,3)): print('pair',w,s,'outside %.1f all round %.1f'%(P(w,s,.2,0),P(w,s,.2,.2)),'single x2 %.1f'%(2*se(w,1.53,.2)))
def fl(width,g=.2,w=2.9):
    def C(n,air):
        q=[solve([(-w/2,w/2,1.53,1.53+t,1),(w/2+g,w/2+g+width,1.53,1.53+t,v),(-w/2-g-width,-w/2-g,1.53,1.53+t,v)],1.53,4.5,n,24,18,air) for v in(0,.5,1)]
        a=2*(q[0]+q[2]-2*q[1]); b=q[2]-q[0]-a; v=-b/2/a; return a*v*v+b*v+q[0]
    r=[1/(299792458*math.sqrt(C(n,False)*C(n,True))) for n in(7,14)]; return 2*r[1]-r[0]
for wd in(1,3,15): print('floating pours',wd,'mm wide each side: %.1f'%fl(wd))
for g in(.4,.6,.8,1.,1.2,1.5): print('2.9 gap',g,'%.1f'%se(2.9,1.53,g))
