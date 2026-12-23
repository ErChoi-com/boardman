src=open('/a/scripts/fd2.py').read().split("print('control")[0]; exec(src)
print('one side .2 %.1f'%Z([(-1.45,1.45,1.53,1.565,1),(1.65,19,1.53,1.565,0)],1.53,4.5,20,18))
print('strips .3 at .2 %.1f'%Z([(-1.45,1.45,1.53,1.565,1),(1.65,1.95,1.53,1.565,0),(-1.95,-1.65,1.53,1.565,0)],1.53,4.5,20,18))
def P(w,s,o,bt,one=False):
    h=1.53;c=[(-s/2-w,-s/2,h,h+t,1),(s/2,s/2+w,h,h+t,-1)]
    if o: c+=[(s/2+w+o,19,h,h+t,0)]+([] if one else [(-19,-s/2-w-o,h,h+t,0)])
    if bt: c+=[(-s/2+bt,s/2-bt,h,h+t,0)]
    return 4*Z(c,h,4.5,20,18)
print('pair .15 both %.1f one %.1f'%(P(.8,.15,.2,0),P(.8,.15,.2,0,True)))
print('pair .8 gap1 outside %.1f outside+between %.1f'%(P(.8,1,.2,0),P(.8,1,.2,.2)))
print('pair 1.2 gap1 outside %.1f outside+between %.1f'%(P(1.2,1,.2,0),P(1.2,1,.2,.2)))
# inner In1: planes at 0 and h+... : top plane .2 above, bottom 1.1 below, er everywhere
h=1.1;c=[(-.075,.075,h,h+t,1)]; g=[(.225,6,h,h+t,0),(-6,-.225,h,h+t,0)]
for nm,cc in(('alone',c),('pour .15',c+g)):
    r=[solve(cc,h,4.5,n,6.5,h+t+.2,True) for n in(7,14)]; zz=[1/(299792458*q*4.5**.5) for q in r]; print('inner',nm,'%.1f'%(2*zz[1]-zz[0]))
