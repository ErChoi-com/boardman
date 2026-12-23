exec(open('/s/aud_fab/close.py').read().split('first=None')[0])
_,p=next(boards());b=pcbnew.LoadBoard(str(p))
A=dig('odb',ex(p,'odb','a'))
for z in b.Zones(): print('zone net',z.GetNetname());
gnd=next(z.GetNet() for z in b.Zones());o=next(q.GetNet() for f in b.GetFootprints() for q in f.Pads() if q.GetNetname() not in('',gnd.GetNetname()))
b.Zones()[0].SetNet(o);pcbnew.SaveBoard(str(p),b);print('odb zone on another net','noticed' if dig('odb',ex(p,'odb','a'))!=A else 'NOT NOTICED')
