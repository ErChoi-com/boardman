src=open('/a/scripts/k1.py').read(); exec(src[:src.index("which=sys.argv")])
E=("Memory_EEPROM:24LC02","24LC02"); B={"+3V3":["R1.1","R2.1","U1.8"],"GND":["U1.4"]}
def od(name,parts,nets):
    n[0]+=1; r=check_design(V.schematic(W/str(n[0]),parts,nets),{}); print('##',name,r['status'],[(f['part'],f['ok'],f['formula'][:70]) for f in r['findings'] if f['check']=='i2c_order'],[q['part'] for q in r['needs'] if q['check']=='i2c_order'],flush=True)
for v in("0","0R","0R0","22R","33"):
    od('swapped behind '+v,{"U1":E,"R1":"4.7k","R2":"4.7k","R3":v,"R4":v},{**B,"SCL":["R1.2","R3.1"],"SDA":["R2.2","R4.1"],"N1":["R3.2","U1.5"],"N2":["R4.2","U1.6"]})
od('swapped behind solder jumpers',{"U1":E,"R1":"4.7k","R2":"4.7k","JP1":("Jumper:SolderJumper_2_Bridged","x"),"JP2":("Jumper:SolderJumper_2_Bridged","x")},{**B,"SCL":["R1.2","JP1.1"],"SDA":["R2.2","JP2.1"],"N1":["JP1.2","U1.5"],"N2":["JP2.2","U1.6"]})
m=("MCU_ST_STM32F1:STM32F103C8Tx","STM32F103C8T6")
od('MCU PB6/PB7 crossed, eeprom right',{"U1":E,"R1":"4.7k","R2":"4.7k","U2":m},{**B,"SCL":["R1.2","U1.6","U2.43"],"SDA":["R2.2","U1.5","U2.42"]})
od('nets SENS_SCL_A...',{"U1":E,"R1":"4.7k","R2":"4.7k"},{**B,"SENS_SCL_A":["R1.2","U1.5"],"SENS_SDA_A":["R2.2","U1.6"]})
od('nets I2CSCL / I2CSDA',{"U1":E,"R1":"4.7k","R2":"4.7k"},{**B,"I2CSCL":["R1.2","U1.5"],"I2CSDA":["R2.2","U1.6"]})
od('nets SCL_SENS, SDA_SENS on 2 buses via PCA9517-like none',{"U1":E,"R1":"4.7k","R2":"4.7k"},{**B,"SCL_SENS":["R1.2","U1.5"],"SDA_SENS":["R2.2","U1.6"]})
od('ADAU SPI use: SCL/CCLK pin on SPI_SCK net',{"U1":E,"R1":"4.7k","R2":"4.7k"},{**B,"SPI_SCK":["R1.2","U1.6"],"SPI_MOSI":["R2.2","U1.5"]})
print('--- battery divider');
for nm,parts in (("10k/10k",("10k","10k")),("100k/27k",("100k","27k"))):
    bd('VIN 0..12 from connector, divider '+nm+' to MCU ADC, full scale 3.3',{"J1":H,"R1":parts[0],"R2":parts[1],"C1":"100n 16V"},{"VIN":["J1.1","R1.1"],"VSENSE":["R1.2","R2.1","C1.1"],"GND":["J1.2","R2.2","C1.2"]},{"nets":{"VIN":[0,12]},"adc":{"VSENSE":{"full_scale":3.3}}},secs=("voltages","worst_case"))
    bd('  the same, VIN as a rail 12',{"J1":H,"R1":parts[0],"R2":parts[1],"C1":"100n 16V"},{"VIN":["J1.1","R1.1"],"VSENSE":["R1.2","R2.1","C1.1"],"GND":["J1.2","R2.2","C1.2"]},{"rails":{"VIN":12},"adc":{"VSENSE":{"full_scale":3.3}}},secs=("voltages","worst_case"))
print('END')
