import sys; sys.path.insert(0,sys.argv[1]); sys.path.insert(1,'/tmp/claude-0/s/507577342354/scratchpad/pkgcheck/lib'); sys.path.insert(0,'/home/user/tracewright/.claude/worktrees/agent-abddfb0107ba6aced/tests/outside')
import glob, traceback, check_package as c
for f in sorted(glob.glob(sys.argv[2]+'/*')):
    try:
        if f.endswith('.drl'):
            h,b,n=c.read_drill(f.split('/')[-1],open(f,'rb').read(),4); print(f[-12:],len(h),b,n)
        elif f.split('.')[-1][0]=='g' and 'job' not in f: print(f[-12:],round(c.read_gerber(f,open(f,'rb').read()).shape.area,3))
    except c.Unreadable as e: print(f[-12:],'UNREADABLE',e); traceback.print_exc(limit=-4)
