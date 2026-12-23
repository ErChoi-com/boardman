import sys
sys.path.insert(0,'/a/wt')
from kicad_mcp.simulate import kicad_value as k, read_value, _spice_value
from kicad_mcp.bus_checks import usb_side
for kind,vals in {'R':["1M","4k7","1,5k","1,000","10k ±1%","10k±1%","1/4W","10k 1/4W","10k 0.25W","100R 1%","100R/1%","49R9","4K99","1k 1 %","10k 1/10W 1%","1k 0,1%","0","0R","0R00","M5","K10","2.2kOhm","10kohms","4.7 K","1e3","1E3Ω","10kΩ/0402","1%","10k 5","10K 0.1% 25ppm/°C","5m","0.005","5mR","R005","5mΩ 1W","2m5","1.0k","1..5k","1M 1%","10k@25C","10k NTC 3950","100 Ohm","100Ω","1'000","10k DNP","DNP 10k","10k*","NC","1kR","22 1/2W","330/0.5W","0.1"],
 'C':["100n","100nF 16V","0.1u","0.1","104","22","22p","22pF NP0","4u7","10uF/10V/X5R","1000p","1n","1000uF 25V","10µ","10 µF 6V3","10uF 6V3","100N","1U","0,1uF","0u1","100nF X7R 0402 10%","1m","4700uF","10uF 10 V","0.1µF/16V","1F","470","2200","100nF±10%"],
 'L':["10uH","10u","4u7H","2.2uH 3A","10mH","1H","100","600R@100MHz","4R7","1n5"]}.items():
    print(kind,{v:k(v,kind) for v in vals})
print('no kind', {v:k(v) for v in ["104","22","100n","600R@100MHz","100","1F","5V"]})
for n in ["USBDP_DN1/PRT_DIS_P1","USBDM_DN1/PRT_DIS_M1","USBDP_UP","USBDM_UP","USBUP_DP","USBUP_DM","USBDN1_DP","USBDN1_DM","USBDP_DN2","USBH_DP1","D1+","D1-","DD-","DP2","DM1","USBDP","DPOS","DNEG","DPLUS","PP","DM","GPIO20/USB_D+","USB1_DP","USB_D_P","USB_D_N","UD+","UDP","UDM","DP/DM","TXD","D0/DP","PA12/USB_DP","PA12/USB1_DM/USB2_DP","DNC","DN","DIO+","HSD1+","HSD-","1D+","1D-","D2N","D+_1","D+1","DP_1","TD+","USB_DP_1","USB0_DP","USB_HS_DP","USB_DPLUS","~{DP}","USB_DP_IN","D+A","DA+"]: print(n,usb_side(n),end='; ')
