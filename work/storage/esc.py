import pcbnew,re,os,tempfile,subprocess
d=tempfile.mkdtemp(); f=d+'/a.kicad_pcb'
b=pcbnew.CreateEmptyBoard()
def wr(s):
    b=pcbnew.CreateEmptyBoard(); t=pcbnew.PCB_TEXT(b); t.SetText(s); b.Add(t); pcbnew.SaveBoard(f,b); x=open(f,'rb').read().decode('utf8','replace'); m=re.search(r'\(gr_text ("(?:[^"\\]|\\.)*"|\S+)',x,re.S); return m.group(1)
for c in list(range(1,32))+[34,92,127,0x85,0xa0,0x2028]: print(c,repr(wr('a'+chr(c)+'b')),end='; ')
print()
base=open(f,encoding='utf8').read()
def rd(raw):
    x=re.sub(r'\(gr_text ("(?:[^"\\]|\\.)*"|\S+)',lambda m:'(gr_text "'+raw+'"',base,count=1,flags=re.S); open(f,'w',encoding='utf8',newline='').write(x)
    try: return [t.GetText() for t in pcbnew.LoadBoard(f).GetDrawings()][0]
    except Exception as e: return 'ERR '+str(e)[:60].replace('\n',' ')
for raw in [r'a\nb',r'a\rb',r'a\tb',r'a\ab',r'a\bb',r'a\fb',r'a\vb',r'a\\b',r'a\"b',r'a\qb',r'a\x41b',r'a\x4zb',r'a\x4142b',r'a\101b',r'a\1b',r'a\7b',r'a\0b',r'a\1012b',r'a\377b',r'a\xe9b',r'a\xc3\xa9b',r"a\'b",r'a\/b',r'a\\nb','a\tb','a\nb','a\rb','a\x01b','a\x7fb',r'a\é',r'a\8b',r'a\nx{slash}b']: print(repr(raw),'->',repr(rd(raw)))
