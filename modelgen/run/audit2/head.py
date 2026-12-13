import sys
for p in sys.argv[1:]:
    b = open(p, 'rb').read(1500).decode('utf-8', 'replace')
    print('=====', p); print(b)
