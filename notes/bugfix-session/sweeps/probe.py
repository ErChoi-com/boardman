import sys,json,subprocess,re; sys.path[:0]=['/w']
import pcbnew
from pathlib import Path
import kicad_mcp
from kicad_mcp.app import load_footprint
from kicad_mcp.project import create_project
w=Path('/tmp/p'); w.mkdir()
pcb=create_project(str(w/'p'),'p')['board']
b=pcbnew.LoadBoard(pcb); V=pcbnew.VECTOR2I_MM
print('stackup flag',b.GetDesignSettings().m_HasStackup,[(i.GetTypeName(),i.GetThickness()) for i in b.GetDesignSettings().GetStackupDescriptor().GetList() if i.GetTypeName()=='copper'] if hasattr(b.GetDesignSettings().GetStackupDescriptor(),'GetList') else dir(b.GetDesignSettings().GetStackupDescriptor())[:60])
parts=['Package_TO_SOT_THT:TO-92_Inline','Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12','Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm_ThermalVias','Package_DIP:DIP-8_W7.62mm','Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical','RF_Module:ESP32-WROOM-32','Connector_PinHeader_1.27mm:PinHeader_1x04_P1.27mm_Vertical','Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm_ThermalVias','Package_CSP:LFCSP-16-1EP_3x3mm_P0.5mm_EP1.6x1.6mm_ThermalVias']
for i,p in enumerate(parts):
    try: fp=load_footprint(p,w)
    except Exception as e: print('no',p,str(e)[:80]); continue
    fp.SetReference(f'P{i}'); fp.SetPosition(V(30+(i%3)*30,30+(i//3)*30)); b.Add(fp)
    print(i,p,sorted({(x.GetAttribute(),x.GetProperty(),x.GetDrillSize().x/1e6,x.GetDrillSize().y/1e6,x.GetSize().x/1e6,x.GetSize().y/1e6) for x in fp.Pads() if x.GetDrillSize().x}))
# via + tracks beside a header hole
b.Save(pcb)
Path(pcb).with_suffix('.kicad_dru').write_text('''(version 1)
(rule "part ring" (condition "A.Type == 'Pad' && A.Pad_Type == 'Through-hole' && A.Fabrication_Property != 'Heatsink pad'") (constraint annular_width (min 0.5mm)))
(rule "heat ring" (condition "A.Type == 'Pad' && A.Pad_Type == 'Through-hole' && A.Fabrication_Property == 'Heatsink pad'") (constraint annular_width (min 0.4mm)))
(rule "pads" (condition "A.Type == 'Pad' && B.Type == 'Pad' && A.Pad_Type == 'SMD' && B.Pad_Type == 'SMD'") (constraint clearance (min 0.5mm)))
''')
subprocess.run(['kicad-cli','pcb','drc','--severity-all','--format','json','--units','mm','-o','/tmp/o.json',pcb],capture_output=True)
r=json.load(open('/tmp/o.json')); import collections
c=collections.defaultdict(list)
for v in r['violations']: c[(v['type'],re.sub(r'.*?\((.*)\)',r'\1',v['description']))].append([i['description'] for i in v['items']])
for k,v in sorted(c.items()):
    if k[0] in ('annular_width','clearance','hole_clearance'): print(k,len(v),v[0])
