import sys;sys.path[:0]=['/w'];import kicad_mcp;from kicad_mcp import design_check as D
P="parts['X']."
for k,vs in {P+'esd_kv':['2000 V','2 kV','8KV','±15 kV','15kV contact',2000,150,99,'2000','0.5','250 V','4000V'],P+'clamp amps':['16 A','500mA','16','1A5'],P+'clamp volts':['18 V','18V5','9.2 V @ 1A'],
P+'vout_tc':['100ppm/K','100 ppm/degC','±50ppm/°C','50ppm/℃','0.01 %/°C','0.3 mV/°C',100,0.02,'1e-4','100 PPM/°C','0.5mV'],P+'rds_on':['85 mΩ','85mohm','85mR',85,'0.085','1R2','50 m'],P+'theta_ja':['35 °C/W','35K/W'],P+'vth':['1.5V','-1.5V'],P+'vgs_max':['±20 V','+/-20V','+-20V'],P+'p_max':['400 mW','0.4'],P+'l':['4.7 uH','4u7'],P+'eff':['90%','0.9',90],P+'vf':['0.45 V','450mV',450],P+'i_max':['3 A','500 mA','500',5000],P+'iq':['25 uA','25'],P+'isat':['3.2A'],
"analog.models['U1'].noise_nv":['3.3 nV/rtHz','3.3nV/sqrt(Hz)','3.3 nV/√Hz','3.3 nV/Hz','1.5 pA/√Hz','2uV',5,'5nV/rt(Hz)','4.5nV/√(Hz)','4.5 nV/Hz^0.5','4.5nV/√hz'],
"analog.models['U1'].gbw":['10 MHz','10M','10'],"analog.models['U1'].gbw_hz":['10 MHz','5V'],"analog.models['D1'].is":['2.5e-9','2.5 nA','10 fA'],"analog.models['D1'].bv":['75 V'],"analog.models['D1'].rs":['0.5','0.5 ohm','500m'],
"analog.ac['C'].passband":['1 kHz','20'],"analog.ac['C'].peak_db":['3 dB','3V'],"analog.ac['C'].atten_db['1k']":['20 dB','20'],"analog.ac['C'].phase_deg['1k']":['45°','45 deg'],"analog.temperature":['25','25 °C',2000,'298K'],"environment.esd_kv":['8 kV',8,'8000 V']}.items():
    out=[]
    for v in vs:
        try:out.append(f'{v!r}={D._num(v,k):.6g}')
        except ValueError as e:out.append(f'{v!r}=REFUSED')
    print(k,' ',', '.join(out))
import re
src=open('/w/kicad_mcp/analog_check.py').read();print(sorted(set(re.findall(r'num\([^,]+,\s*f?"([^"]+)"',src)))[:60])
