import sys, json, shutil, re, time
from pathlib import Path
sys.path[:0]=['/repo','/w']
from kicad_mcp import design_check as D
v=sys.argv[1]
T=[('rails','5'),('rails','5V'),('rails',' 3.3 V'),('rails','3v3'),('rails','3V3'),('rails','12 VDC'),('rails','1M'),('rails','5.0V'),('rails','+5V'),('rails','-12'),('rails',0),('rails','0'),('rails',0.0),
('loads','500m'),('loads','0.5A'),('loads','100mA'),('loads','100 mA'),('loads','1e-3'),('loads','200uA'),('loads','0,5'),
("crystals['Y1'].load_pf",'18p'),("crystals['Y1'].load_pf",'18pF'),("crystals['Y1'].load_pf",'18'),("crystals['Y1'].freq_mhz",'8M'),("crystals['Y1'].freq_mhz",'8'),("crystals['Y1'].freq_mhz",'8MHz'),("crystals['Y1'].freq_mhz",'32.768k'),
("leds['D1'].max_ma",'20m'),("leds['D1'].max_ma",'20mA'),("leds['D1'].max_ma",20),("parts['U1'].fsw",'150k'),("parts['U1'].fsw",'1.5M'),("parts['U1'].fsw",'1.5Meg'),("parts['U1'].r",'4k7'),("parts['U1'].eff",0.9),("parts['U1'].eff",'90%'),("parts['U1'].theta_ja",'60 C/W'),("parts['Q1'].vgs_max",'±20'),("parts['U1'].iq",'5m'),("parts['U1'].iq",5),("parts['U1'].rds_on",'8m'),("parts['L1'].l",'33u'),("parts['L1'].l",'33uH'),
("i2c['SCL'].cb_pf",'50p'),("i2c['SCL'].cb_pf",50),("derating['cap_voltage_ceramic']",0.5),("ambient_c_max",'60C'),("copper.temp_rise_c",10),("filters",'1.6k'),("filters",'0'),("analog.x.noise_nv",'5')]
from kicad_mcp.design_check import _num,_want
for w,x in T:
    try: r=_num(x,(f"{w}['N']" if w in('rails','loads','filters') else w))
    except Exception as e: r=type(e).__name__+' '+str(e)[:90]
    print(v,w,repr(x),r)
for x in ['12±5%','1.6k±10%','±15%','5V±5%','2.5 ± 0.05','20±1','3.3V +/- 3%','10kHz±10%','1M±5%','0±0.1',[0,3.3],['0','3.3V'],'-3dB']:
    try: r=_want(x,10.0,"nets['N']")
    except Exception as e: r=type(e).__name__+' '+str(e)[:90]
    print(v,'want',x,r)
