import sys;sys.argv=['x'];src=open('/s/aud_fab/fwm/run.py').read().split('for chip,name in')[0];exec(src)
s=sch(*F1);o=F.run_firmware(s,str(D/'bbsram.elf'),seconds=0.02);print(o);print(open(o['dir']+'/renode.log').read()[-1500:])
o=F.run_firmware(sch(*F0),str(D/'pmaend.elf'),seconds=0.02);print(o['errors'],o['not_modelled'],open(o['dir']+'/renode.log').read()[-900:])
