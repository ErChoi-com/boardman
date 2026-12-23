import re
keep='Device power MCU_ST_STM32F1 Regulator_Linear Regulator_Switching Sensor Connector Connector_Generic Switch Interface_USB Simulation_SPICE Amplifier_Operational Transistor_FET Transistor_BJT Memory_EEPROM Mechanical Diode Logic_LevelTranslator'.split()
t=open('/usr/share/kicad/template/sym-lib-table').read()
print(t[:300])
out=[l for l in t.splitlines() if '(lib ' not in l or any(re.search(r'\(name "?%s"?\)'%k,l) for k in keep)]
open('/tmp/h/.config/kicad/10.0/sym-lib-table','w').write('\n'.join(out)+'\n'); print(len(out))
