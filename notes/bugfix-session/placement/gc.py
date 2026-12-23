import sys,re;sys.path[:0]=['/w','/w/tests'];from pathlib import Path;import tempfile
import test_exports as T;from kicad_mcp import exports
d=T._design(Path(tempfile.mkdtemp()));t=Path(exports.export_fabrication(d['board'],'gencad')['file']).read_bytes().decode('latin-1').replace('\r\n','\n')
g=lambda x:T._norm(T._gencad(x));b=g(t);print('devices',re.findall(r'DEVICE "DEV_.*"\nPART "(.*)"',t),'normalised',b.count('<one of its parts>'))
# every single line dropped, every single line changed: which are let through?
ls=t.split('\n');dr=[l for i,l in enumerate(ls) if l.strip() and g('\n'.join(ls[:i]+ls[i+1:]))==b];ch=[l for i,l in enumerate(ls) if l.strip() and g('\n'.join(ls[:i]+[l[:-1]+'~'+l[-1]]+ls[i+1:]))==b]
print('lines',len(ls),'dropped unnoticed',dr,'changed unnoticed',ch)
# every PART set to every value
vals={'10k','4k7','1k','100n','X',*re.findall(r'Value: (.*)"',t)};ok={}
for m in re.finditer(r'DEVICE "DEV_(.*)"\nPART "(.*)"',t):
    for v in vals:
        x=t[:m.start(2)]+v+t[m.end(2):]
        if g(x)==b:ok.setdefault(m[1],set()).add(v)
print('accepted',ok)
bl=re.findall(r'\nCOMPONENT .*?(?=\nCOMPONENT|\$END)',t,re.S);print('components',len(bl),'missing one noticed',all(g(t.replace(x,'',1))!=b for x in bl))
sh=re.findall(r'\nSHAPE ".*?(?=\nSHAPE|\n\$END)',t.split('$ENDSHAPES')[0],re.S);print('shapes',len(sh),'missing one noticed',all(g(t.replace(x,'',1))!=b for x in sh))
q=t.replace('Value: 4k7"','Value: 4k7 "x""');print('value with a quote still parsed',g(q).count('<one of its parts>'))
# PDF
import zlib
P=lambda raw:b'stream\n'+raw+b'\nendstream';z=zlib.compress(b'abc 1 2 m'*20)
print('pdf: trailing junk after the stream unnoticed',T._pdf_text(P(z))==T._pdf_text(P(z+b'JUNK')),'; other compression level unnoticed',T._pdf_text(P(z))==T._pdf_text(P(zlib.compress(b'abc 1 2 m'*20,1))),'; cut stream unnoticed',T._pdf_text(P(z))==T._pdf_text(P(z[:-3])))
p=Path(exports.export_schematic(d['schematic'],'pdf')['files'][0]).read_bytes();x=T._pdf_text(p);print('real pdf streams',len(re.findall(rb'(?<!end)stream\r?\n',p)),'left packed',len(re.findall('stream\nx[\x01\x5e\x9c\xda]',x)))
y=T._norm(x);print('what _norm removes from the unpacked pdf',[m for r in(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?",r"D:\d{4}[:\d]*[+\-Z']*[\d']*",r"\d{8}\.\d{6}",r"%%CreationDate:.*") for m in re.findall(r,x)])
