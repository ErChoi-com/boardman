import yaml,sys
B='/tmp/claude-0/s/507577342354/scratchpad/audit_src/stm32-data/data/registers/'
def load(f):
    d=yaml.safe_load(open(B+f+'.yaml')); return d
if __name__=='__main__':
    for f in sys.argv[1:]:
        d=load(f)
        print('=====',f)
        for k,v in d.items():
            if k.startswith('block/'):
                print(k, ' '.join(f"{i['name']}@{i['byte_offset']:x}" for i in v['items']))
