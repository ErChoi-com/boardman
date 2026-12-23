import re
s=open('/v/im1.py').read().replace("'er':4.5","'epsilon_r':4.5,'index':0"); i=[1,2,3]
for k in i: s=s.replace("'index':0",f"'index':{k}",1)
s=s.split('# 2 layer')[0]
exec(s)
for w,s_ in ((.3,.2),(.25,.1),(.8,.15),(.2,.6)):
    p=ROOT/f'g{w}{s_}.kicad_pcb'; b,N=netted(p,2,[('USB_D+',pcbnew.F_Cu,(105,70),(145,70),w),('USB_D-',pcbnew.F_Cu,(105,70+w+s_),(145,70+w+s_),w)]); pcbnew.SaveBoard(str(p),b)
    print(w,s_,net_lengths(str(p))['pairs'])
