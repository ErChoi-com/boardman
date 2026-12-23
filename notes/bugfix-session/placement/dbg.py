import sys;sys.path[:0]=['/w'];import kicad_mcp;from kicad_mcp import firmware as F;from pathlib import Path
L=Path('/tmp/l.log')
def ln(a):return f'12:00:00.0000 [WARNING] sysbus: [cpu: 0x8000123] WriteDoubleWord to non existing peripheral at 0x{a:X}, value 0x7.\n'
for p in('STM32F407VGT6','nRF52840','STM32WB55CGU6','STM32U575ZIT6','GD32E230','ATSAMD21G18','RP2040'):
    for a in(0xE0042004,0x5C001004,0x40020000,0x12345678):
        L.write_text(ln(a));print(p,hex(a),F._nothing_there(L,p))
