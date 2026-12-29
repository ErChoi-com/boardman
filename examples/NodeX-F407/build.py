"""Build the NodeX-F407 board from scratch with the server's own tools (the same functions the MCP
tools call). Re-running rebuilds the project in ./NodeX-F407/ from nothing.

This file: project, seven sub-sheets, every part, the connections, automatic sheet layout, intent.json.
The board is made by pcb.py. README.md says where each choice of part comes from.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from kicad_mcp.design import project  # noqa: E402
from kicad_mcp.sch import hierarchy, schematic as SC, sch_autoplace  # noqa: E402
from kicad_mcp.kicad import cli, sexpr as S  # noqa: E402

NAME = "NodeX-F407"
OUT = HERE / NAME

# ----------------------------------------------------------------------------- footprints
R0603 = "Resistor_SMD:R_0603_1608Metric"
C0603 = "Capacitor_SMD:C_0603_1608Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"
C1210 = "Capacitor_SMD:C_1210_3225Metric"
LED0603 = "LED_SMD:LED_0603_1608Metric"
SMA, SMB, SOD123 = "Diode_SMD:D_SMA", "Diode_SMD:D_SMB", "Diode_SMD:D_SOD-123"
CP8, CP10 = "Capacitor_THT:CP_Radial_D8.0mm_P3.50mm", "Capacitor_THT:CP_Radial_D10.0mm_P5.00mm"
IND = "Inductor_SMD:L_Bourns_SRR1260"
FUSE = "Fuse:Fuse_1812_4532Metric"
JMP = "Jumper:SolderJumper-2_P1.3mm_Open_RoundedPad1.0x1.5mm"
BTN = "Button_Switch_SMD:SW_SPST_TL3342"
SOIC8 = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"


def hdr(n, rows=1):
    return (f"Connector_PinHeader_2.54mm:PinHeader_{rows}x{n:02d}_P2.54mm_Vertical")


# ----------------------------------------------------------------------------- parts
# ref: (lib_id, value, footprint, sheet)
P = {}


def part(ref, lib, value, fp, sheet):
    P[ref] = (lib, value, fp, sheet)


def R(ref, value, sheet):
    part(ref, "Device:R", value, R0603, sheet)


def C(ref, value, sheet, fp=C0603):
    part(ref, "Device:C", value, fp, sheet)


# power
part("J1", "Connector_Generic:Conn_01x02", "12V IN",
     "Connector_Phoenix_MSTB:PhoenixContact_MSTBA_2,5_2-G-5,08_1x02_P5.08mm_Horizontal", "power")
part("Q1", "Transistor_FET:AO3401A", "AO3401A", "Package_TO_SOT_SMD:SOT-23", "power")
R("R1", "100k", "power")
part("DZ1", "Device:D_Zener", "BZT52C8V2", SOD123, "power")  # 8.7 V at most: Q1's gate takes 12
part("F1", "Device:Polyfuse", "2A 24V", FUSE, "power")
part("D1", "Device:D_TVS", "SMBJ16A", SMB, "power")
part("C1", "Device:C_Polarized", "100u 25V", CP8, "power")
C("C2", "10u 50V", "power", C1210)
C("C3", "100n 50V", "power")
part("U2", "Regulator_Switching:LM2596S-5", "LM2596S-5", "Package_TO_SOT_SMD:TO-263-5_TabPin3", "power")
part("L1", "Device:L", "33u", IND, "power")
part("D2", "Device:D_Schottky", "SS34", SMA, "power")
part("C4", "Device:C_Polarized", "330u 35V", CP10, "power")
C("C5", "100n 16V", "power")
part("U3", "Regulator_Switching:LM2596S-ADJ", "LM2596S-ADJ", "Package_TO_SOT_SMD:TO-263-5_TabPin3", "power")
part("L2", "Device:L", "33u", IND, "power")
part("D3", "Device:D_Schottky", "SS34", SMA, "power")
R("R2", "1.2k", "power")
R("R3", "6.2k", "power")  # 1.23 V x (1 + 6.2 / 1.2) = 7.59 V: room for D4 to clamp below U11's 11.8 V
part("C6", "Device:C_Polarized", "330u 35V", CP10, "power")  # carries U3's input ripple
part("C7", "Device:C_Polarized", "330u 35V", CP10, "power")
C("C8", "100n 50V", "power")
part("F2", "Device:Polyfuse", "2A 24V", FUSE, "power")
part("D4", "Device:D_TVS", "SMBJ8.5A", SMB, "power")
# stable with a ceramic at its output (the AMS1117 family asks for some ESR); same pins
part("U4", "Regulator_Linear:TLV1117-33", "TLV1117LV33 3.3V", "Package_TO_SOT_SMD:SOT-223-3_TabPin2", "power")
C("C9", "10u 16V", "power", C1210)
C("C10", "22u 10V", "power", C1210)
part("FB1", "Device:FerriteBead", "600R@100MHz", "Inductor_SMD:L_0603_1608Metric", "power")
C("C11", "1u", "power", C0805)
C("C12", "10u", "power", C0805)
C("C13", "100n", "power")
R("R4", "1.5k", "power")
part("D7", "Device:LED", "green", LED0603, "power")
R("R5", "330", "power")
part("D8", "Device:LED", "green", LED0603, "power")
part("TP1", "Connector:TestPoint", "12V", "TestPoint:TestPoint_Pad_D1.0mm", "power")
part("TP2", "Connector:TestPoint", "3V3", "TestPoint:TestPoint_Pad_D1.0mm", "power")

# mcu
part("U1", "MCU_ST_STM32F4:STM32F407VGTx", "STM32F407VGT6", "Package_QFP:LQFP-100_14x14mm_P0.5mm", "mcu")
for i in range(14, 21):
    C(f"C{i}", "100n", "mcu")
C("C21", "4.7u", "mcu", C0805)
C("C22", "2.2u", "mcu", C0805)
C("C23", "2.2u", "mcu", C0805)
part("Y1", "Device:Crystal_GND24", "8MHz CL8p", "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm", "mcu")
C("C24", "6.8p", "mcu")
C("C25", "6.8p", "mcu")
part("SW1", "Switch:SW_Push", "RESET", BTN, "mcu")
R("R6", "10k", "mcu")
C("C26", "100n", "mcu")
R("R7", "10k", "mcu")
part("JP1", "Jumper:SolderJumper_2_Open", "BOOT0", JMP, "mcu")
R("R8", "10k", "mcu")

# local: what the microcontroller has round it on this board
part("J2", "Connector_Generic:Conn_02x05_Odd_Even", "SWD",
     "Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical", "local")
part("U5", "Memory_Flash:W25Q32JVSS", "W25Q32JVSS", "Package_SO:SOIC-8_5.3x5.3mm_P1.27mm", "local")
C("C27", "100n", "local")
C("C28", "10u", "local", C0805)
R("R9", "10k", "local")
R("R10", "10k", "local")
R("R45", "10k", "local")  # /WP: PD3 floats until the firmware sets it
part("SW2", "Switch:SW_Push", "USER", BTN, "local")
R("R11", "10k", "local")
for led, r in (("D9", "R12"), ("D10", "R13"), ("D11", "R14")):
    R(r, "330", "local")
part("D9", "Device:LED", "red", LED0603, "local")
part("D10", "Device:LED", "red", LED0603, "local")
part("D11", "Device:LED", "green", LED0603, "local")
part("J3", "Connector_Generic:Conn_01x04", "DEBUG UART", hdr(4), "local")

# usb_can
part("J4", "Connector:USB_C_Receptacle_USB2.0_16P", "USB-C",
     "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", "usb_can")
part("U6", "Power_Protection:USBLC6-2SC6", "USBLC6-2SC6", "Package_TO_SOT_SMD:SOT-23-6", "usb_can")
R("R15", "5.1k", "usb_can")
R("R16", "5.1k", "usb_can")
R("R17", "0", "usb_can")  # the STM32F4 matches the line inside (AN4879); the pads stay for tuning
R("R18", "0", "usb_can")
R("R19", "12k", "usb_can")
R("R20", "20k", "usb_can")
C("C29", "1u", "usb_can", C0805)
R("R21", "1M", "usb_can")
C("C30", "4.7n", "usb_can")
part("U7", "Interface_CAN_LIN:SN65HVD233", "SN65HVD233", SOIC8, "usb_can")  # its bus pins take 36 V
C("C31", "100n", "usb_can")
# KiCad has no symbol for the ESD2CAN24-Q1; the NUP2105L is the same pin for pin. 3 pF a line, an SMBJ24CA has 300
part("D5", "Power_Protection:NUP2105L", "ESD2CAN24-Q1", "Package_TO_SOT_SMD:SOT-23", "usb_can")
part("JP2", "Jumper:SolderJumper_2_Open", "CAN TERM", JMP, "usb_can")
part("R22", "Device:R", "120", "Resistor_SMD:R_1206_3216Metric", "usb_can")
part("J5", "Connector_Generic:Conn_01x03", "CAN", hdr(3), "usb_can")
R("R23", "330", "usb_can")
part("D12", "Device:LED", "red", LED0603, "usb_can")

# analog
part("J6", "Connector_Generic:Conn_01x06", "AIN", hdr(6), "analog")
for i, r in enumerate(("R24", "R25", "R26", "R27")):
    R(r, "1k", "analog")
    C(f"C{33 + i}", "10n", "analog")
part("U8", "Amplifier_Operational:MCP6002-xSN", "MCP6002", SOIC8, "analog")
part("U9", "Amplifier_Operational:MCP6002-xSN", "MCP6002", SOIC8, "analog")
C("C37", "100n", "analog")
C("C38", "100n", "analog")
part("TH1", "Device:Thermistor_NTC", "10k B3950", R0603, "analog")
R("R28", "10k", "analog")
C("C39", "100n", "analog")
R("R29", "56k", "analog")
R("R30", "10k", "analog")
C("C40", "100n", "analog")
R("R31", "22k", "analog")
R("R32", "10k", "analog")
C("C41", "100n", "analog")
part("U10", "Analog_ADC:ADS1115IDGS", "ADS1115", "Package_SO:TSSOP-10_3x3mm_P0.5mm", "analog")
C("C42", "100n", "analog")
C("C43", "10u", "analog", C0805)
R("R33", "4.7k", "analog")
R("R34", "4.7k", "analog")
for i in range(4):
    R(f"R{35 + i}", "1k", "analog")
    C(f"C{44 + i}", "100n", "analog")
part("J7", "Connector_Generic:Conn_01x06", "ADS IN", hdr(6), "analog")

# motor
part("U11", "Driver_Motor:DRV8833PWP", "DRV8833",
     "Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm_Mask2.46x2.31mm_ThermalVias", "motor")
part("C48", "Device:C_Polarized", "100u 25V", CP8, "motor")
C("C49", "100n 50V", "motor")
C("C54", "10u 50V", "motor", C1210)
C("C50", "2.2u", "motor", C0805)
C("C51", "10n 50V", "motor")
R("R39", "10k", "motor")
R("R40", "4.7k", "motor")  # against PA15's own pull-up at reset: 0.45 V at most, U11 wants under 0.5
part("J8", "Connector_Generic:Conn_01x04", "MOTORS", hdr(4), "motor")
part("J9", "Connector_Generic:Conn_01x04", "ENCODER", hdr(4), "motor")
R("R41", "10k", "motor")
R("R42", "10k", "motor")
R("R43", "1k", "motor")
R("R44", "1k", "motor")
C("C52", "10n", "motor")
C("C53", "10n", "motor")

# io
part("J10", "Connector_Generic:Conn_02x10_Odd_Even", "EXP PE", hdr(10, 2), "io")
part("J11", "Connector_Generic:Conn_02x06_Odd_Even", "EXP2", hdr(6, 2), "io")
for i in range(1, 5):
    part(f"H{i}", "Mechanical:MountingHole", "M3", "MountingHole:MountingHole_3.2mm_M3", "io")

# What the value alone doesn't settle, as hidden fields. Any part with the same figures will do (README.md)
FIELDS = {
    "C4 C6 C7": {"MPN": "EEU-FR1V331"}, "L1 L2": {"MPN": "SRR1260-330M"}, "FB1": {"MPN": "BLM18AG601SN1D"},
    "D2 D3": {"MPN": "SSA34"}, "U4": {"MPN": "TLV1117LV33DCYR"}, "Y1": {"MPN": "CX3225SA08000D0GTWL1"},
    "J4": {"MPN": "TYPE-C-31-M-12"},
    "C11 C13 C14 C15 C16 C17 C18 C19 C20 C21 C22 C23 C26 C27 C29 C31 C37 C38 C39 C40 C41 C42 C44 C45 C46 C47 C50 C52 C53":
        {"Voltage": "16V"},
    "C12 C28 C43": {"Voltage": "10V"}, "C24 C25 C33 C34 C35 C36": {"Voltage": "50V"},
}

# ----------------------------------------------------------------------------- connections
# Pins as "REF.X": X is a pin number, or a pin name (every pin with that name).
N = defaultdict(list)
POWER = {"GND", "+12V", "+5V", "+3V3", "+3.3VA", "+7.5V", "VBUS"}
NC = []


def net(name, *pins):
    N[name] += pins


def two(a, b, *refs):  # each two-pin part from net a to net b
    for r in refs:
        net(a, f"{r}.1")
        net(b, f"{r}.2")


# power
net("VIN_RAW", "J1.1", "Q1.D")
net("GND", "J1.2")
net("VIN_PROT", "Q1.S", "F1.1", "DZ1.1")          # zener cathode on source
net("Q1_G", "Q1.G", "R1.1", "DZ1.2")
net("GND", "R1.2")
net("+12V", "F1.2", "TP1.1", "U2.VIN", "U3.VIN")
two("+12V", "GND", "D1", "C1", "C2", "C3", "C6")
net("SW5", "U2.OUT", "L1.1", "D2.1")
net("GND", "D2.2", "U2.GND", "U2.5", "U3.GND", "U3.5")
net("+5V", "L1.2", "U2.FB", "U4.VI", "R4.1")
two("+5V", "GND", "C4", "C5", "C9")
net("SW_MOT", "U3.OUT", "L2.1", "D3.1")
net("GND", "D3.2")
net("MOT_SUPPLY", "L2.2", "F2.1", "R3.1")  # sensed before F2: behind it, a tripped F2 would drive U3 to full on
two("MOT_SUPPLY", "GND", "C7", "C8")
net("+7.5V", "F2.2")
two("+7.5V", "GND", "D4")
net("MOT_FB", "R3.2", "R2.1", "U3.FB")
net("GND", "R2.2")
net("+3V3", "U4.VO", "FB1.1", "TP2.1", "R5.1")
net("GND", "U4.GND")
two("+3V3", "GND", "C10")
net("+3.3VA", "FB1.2")
two("+3.3VA", "GND", "C11", "C12", "C13")
net("LED_5V", "R4.2", "D7.2")
net("GND", "D7.1")
net("LED_3V3", "R5.2", "D8.2")
net("GND", "D8.1")

# Rails ERC can't see a source for, each checked: where the supply really comes in, and why no
# power-output pin is on the net. One PWR_FLAG at that point (applied after layout, in build()).
PWR_FLAGS = [
    ("C2.2", "GND: comes in on the input jack J1.2, a passive pin; the flag stands at C2, a ground\n"
             "point with room for it. With it ERC warns that U11's AISEN / BISEN (typed bidirectional) sit on a\n"
             "driven net: they are grounded on purpose, the DRV8833 datasheet's wiring for no current limit"),
    ("F1.2", "+12V: the input jack through Q1 and fuse F1, all passive pins"),
    ("L1.2", "+5V: U2's buck output after inductor L1 (U2.OUT drives SW5, not this net)"),
    ("F2.2", "+7.5V: U3's buck output after L2 and fuse F2"),
    ("FB1.2", "+3.3VA: +3V3 (U4.VO) through ferrite FB1"),
    ("J4.A4", "VBUS: from the USB host, on the connector's passive pins"),
    ("C50.1", "DRV_VINT: the DRV8833's internal 3.3 V regulator; KiCad's symbol types VINT as a power input"),
]

# mcu
net("+3V3", "U1.VDD", "U1.VBAT")
net("+3.3VA", "U1.VDDA", "U1.VREF+")
net("GND", "U1.VSS", "U1.VSSA")
two("+3V3", "GND", *[f"C{i}" for i in range(14, 22)])
net("VCAP1", "U1.VCAP_1", "C22.1")
net("VCAP2", "U1.VCAP_2", "C23.1")
net("GND", "C22.2", "C23.2")
net("OSC_IN", "U1.PH0", "Y1.1", "C24.1")
net("OSC_OUT", "U1.PH1", "Y1.3", "C25.1")
net("GND", "Y1.2", "Y1.4", "C24.2", "C25.2")
net("NRST", "U1.NRST", "SW1.1", "R6.2", "C26.1", "J2.10")
net("GND", "SW1.2", "C26.2")
net("+3V3", "R6.1")
net("BOOT0", "U1.BOOT0", "R7.1", "JP1.1")
net("GND", "R7.2")
net("+3V3", "JP1.2")
net("BOOT1", "U1.PB2", "R8.1")
net("GND", "R8.2")
net("+3V3", "J2.1")
net("GND", "J2.3", "J2.5", "J2.9")
net("SWDIO", "U1.PA13", "J2.2")
net("SWCLK", "U1.PA14", "J2.4")
net("SWO", "U1.PB3", "J2.6")
NC += ["J2.7", "J2.8"]
net("SPI_SCK", "U1.PA5", "U5.6")
net("SPI_MISO", "U1.PA6", "U5.2")
net("SPI_MOSI", "U1.PA7", "U5.5")
net("FL_CS", "U1.PA4", "U5.1", "R9.2")
net("FL_WP", "U1.PD3", "U5.3", "R45.2")
net("FL_HOLD", "U5.7", "R10.2")
net("+3V3", "U5.8", "R9.1", "R10.1", "R45.1")
net("GND", "U5.4")
two("+3V3", "GND", "C27", "C28")
net("USR_BTN", "U1.PC13", "SW2.1", "R11.2")
net("GND", "SW2.2")
net("+3V3", "R11.1")
for led, r, pin, nm in (("D9", "R12", "PA8", "STAT"), ("D10", "R13", "PB9", "ERR"), ("D11", "R14", "PD4", "OK")):
    net("+3V3", f"{r}.1")
    net(f"LED_{nm}_A", f"{r}.2", f"{led}.2")
    net(f"LED_{nm}_K", f"{led}.1", f"U1.{pin}")
net("+3V3", "J3.1")
net("USART3_TX", "U1.PD8", "J3.2")
net("USART3_RX", "U1.PD9", "J3.3")
net("GND", "J3.4")
# MCU signals that leave the sheet
for nm, pin in (("AIN_A_BUF", "PA0"), ("AIN_B_BUF", "PA3"), ("AIN_C_BUF", "PB0"), ("AIN_D_BUF", "PC0"),
                ("BOARD_TEMP", "PB1"), ("VIN_SENSE", "PC2"), ("VM_SENSE", "PC3"), ("VBUS_SENSE", "PA9"),
                ("USB_DM_MCU", "PA11"), ("USB_DP_MCU", "PA12"), ("CAN_RX", "PD0"), ("CAN_TX", "PD1"),
                ("I2C_SCL", "PB6"), ("I2C_SDA", "PB7"), ("DRV_AIN1", "PD12"), ("DRV_AIN2", "PD13"),
                ("DRV_BIN1", "PD14"), ("DRV_BIN2", "PD15"), ("DRV_nSLEEP", "PA15"), ("DRV_nFAULT", "PB14"),
                ("ENC_A", "PC6"), ("ENC_B", "PC7")):
    net(nm, f"U1.{pin}")
for i in range(16):
    net(f"EXP_PE{i}", f"U1.PE{i}")
for pin in ("PB10", "PB11", "PB12", "PB13", "PC8", "PC9", "PC10", "PC11"):
    net(f"EXP_{pin}", f"U1.{pin}")
NC += [f"U1.{p}" for p in ("PA1", "PA2", "PA10", "PB4", "PB5", "PB8", "PB15", "PC1", "PC4", "PC5", "PC12",
                           "PC14", "PC15", "PD2", "PD5", "PD6", "PD7", "PD10", "PD11")]

# usb_can
net("VBUS", "J4.A4", "J4.A9", "J4.B4", "J4.B9", "U6.5", "R19.1")
net("GND", "J4.A1", "J4.A12", "J4.B1", "J4.B12", "U6.2")
two("VBUS", "GND", "C29")
net("CC1", "J4.A5", "R15.1")
net("CC2", "J4.B5", "R16.1")
net("GND", "R15.2", "R16.2")
net("USB_DP_CONN", "J4.A6", "J4.B6", "U6.3")
net("USB_DM_CONN", "J4.A7", "J4.B7", "U6.1")
NC += ["J4.A8", "J4.B8"]
net("USB_DP_ESD", "U6.4", "R18.1")
net("USB_DM_ESD", "U6.6", "R17.1")
net("USB_DM_MCU", "R17.2")
net("USB_DP_MCU", "R18.2")
net("VBUS_SENSE", "R19.2", "R20.1")
net("GND", "R20.2")
net("USB_SHIELD", "J4.SH", "R21.1", "C30.1")
net("GND", "R21.2", "C30.2")
net("CAN_TX", "U7.D")
net("CAN_RX", "U7.R", "D12.1")
net("+3V3", "U7.VCC", "R23.1")
net("GND", "U7.GND", "U7.Rs", "U7.LBK")
two("+3V3", "GND", "C31")
net("CAN_H", "U7.CANH", "J5.1", "D5.1", "JP2.1")
net("CAN_L", "U7.CANL", "J5.2", "D5.2", "R22.2")
net("CAN_TERM", "JP2.2", "R22.1")
net("GND", "D5.3", "J5.3")
net("LED_CAN_A", "R23.2", "D12.2")

# analog
net("+3.3VA", "J6.5")
net("GND", "J6.6")
for ch, (r, c, op, unit_pins) in zip("ABCD", (("R24", "C33", "U8", ("3", "2", "1")), ("R25", "C34", "U8", ("5", "6", "7")),
                                             ("R26", "C35", "U9", ("3", "2", "1")), ("R27", "C36", "U9", ("5", "6", "7")))):
    pos, neg, out = unit_pins
    net(f"AIN_{ch}_RAW", f"J6.{'ABCD'.index(ch) + 1}", f"{r}.1")
    net(f"AIN_{ch}_F", f"{r}.2", f"{c}.1", f"{op}.{pos}")
    net("GND", f"{c}.2")
    net(f"AIN_{ch}_BUF", f"{op}.{neg}", f"{op}.{out}")
net("+3.3VA", "U8.8", "U9.8")
net("GND", "U8.4", "U9.4")
two("+3.3VA", "GND", "C37", "C38")
net("BOARD_TEMP", "TH1.1", "R28.2", "C39.1")
net("GND", "TH1.2", "C39.2")
net("+3.3VA", "R28.1")
net("+12V", "R29.1")
net("VIN_SENSE", "R29.2", "R30.1", "C40.1")
net("GND", "R30.2", "C40.2")
net("+7.5V", "R31.1")
net("VM_SENSE", "R31.2", "R32.1", "C41.1")
net("GND", "R32.2", "C41.2")
net("GND", "U10.ADDR", "U10.GND")
NC += ["U10.ALERT/RDY"]
net("+3.3VA", "U10.VDD")
two("+3.3VA", "GND", "C42", "C43")
net("I2C_SDA", "U10.SDA", "R34.2")
net("I2C_SCL", "U10.SCL", "R33.2")
net("+3V3", "R33.1", "R34.1")
for i in range(4):
    net(f"ADS_RAW{i}", f"J7.{i + 1}", f"R{35 + i}.1")
    net(f"ADS_A{i}", f"R{35 + i}.2", f"C{44 + i}.1", f"U10.AIN{i}")
    net("GND", f"C{44 + i}.2")
net("+3.3VA", "J7.5")
net("GND", "J7.6")

# motor
net("DRV_nSLEEP", "U11.1", "R40.1")
net("GND", "R40.2")
net("MOT_A_P", "U11.AOUT1", "J8.1")
net("MOT_A_N", "U11.AOUT2", "J8.2")
net("MOT_B_N", "U11.BOUT2", "J8.3")  # in the order of U11's pins: no motor track crosses another
net("MOT_B_P", "U11.BOUT1", "J8.4")
net("GND", "U11.AISEN", "U11.BISEN", "U11.GND")
net("DRV_nFAULT", "U11.8", "R39.2")
net("+3V3", "R39.1")
net("DRV_BIN1", "U11.BIN1")
net("DRV_BIN2", "U11.BIN2")
net("DRV_AIN1", "U11.AIN1")
net("DRV_AIN2", "U11.AIN2")
net("+7.5V", "U11.VM", "C51.2")
two("+7.5V", "GND", "C48", "C49", "C54")
net("DRV_VCP", "U11.VCP", "C51.1")
net("DRV_VINT", "U11.VINT", "C50.1")
net("GND", "C50.2")
net("+3V3", "J9.1", "R41.1", "R42.1")
net("GND", "J9.2")
net("ENC_A_RAW", "J9.3", "R41.2", "R43.1")
net("ENC_B_RAW", "J9.4", "R42.2", "R44.1")
net("ENC_A", "R43.2", "C52.1")
net("ENC_B", "R44.2", "C53.1")
net("GND", "C52.2", "C53.2")

# io: supply on the first pins and ground on the last
net("+3V3", "J10.1", "J10.2")
for i in range(16):
    net(f"EXP_PE{i}", f"J10.{i + 3}")
net("GND", "J10.19", "J10.20")
net("+3V3", "J11.1", "J11.2")
for i, pin in enumerate(("PB10", "PB11", "PB12", "PB13", "PC8", "PC9", "PC10", "PC11")):
    net(f"EXP_{pin}", f"J11.{i + 3}")
net("GND", "J11.11", "J11.12")

# each sheet, with the spacings (mm) that drew it best among some tried: fewest overlaps and caps far from their pin
SHEETS = {
    "power": {"clearance": 3.81, "pin_lane": 10.16},
    "mcu": {"clearance": 3.81, "sat_lane": 3.81, "block_gap": 10.16},
    "local": {"pin_lane": 12.7, "sat_lane": 5.08},
    "usb_can": {"clearance": 7.62, "text_clearance": 2.54, "pin_lane": 10.16, "sat_lane": 5.08, "block_gap": 17.78},
    "analog": {"clearance": 3.81, "pin_lane": 12.7},
    "motor": {"clearance": 7.62, "pin_lane": 10.16, "label_length": 40.0},
    "io": {"pin_lane": 7.62, "sat_lane": 5.08, "block_gap": 10.16},
}

# What the board must do and what its parts stand, for check_board. Nets by the names used here: build() writes
# intent.json with the names KiCad gives them. Where the figures come from: README.md.
SIGNAL = [0, 3.4]  # a net off a plug that carries a 3.3 V signal
INTENT = {
    # 10 V: below that U3 can't hold the motor supply. 14 V: under what D1 stands off, over a charged 3-cell pack
    "rails": {"+12V": {"nom": 12, "min": 10, "max": 14}, "+5V": {"nom": 5, "min": 4.8, "max": 5.2},
              "+3V3": {"nom": 3.3, "min": 3.2, "max": 3.4}, "+3.3VA": {"nom": 3.3, "min": 3.2, "max": 3.4},
              "MOT_SUPPLY": {"nom": 7.59, "min": 7.1, "max": 8.1}, "+7.5V": {"nom": 7.59, "min": 7.1, "max": 8.1},
              "VBUS": {"nom": 5, "min": 4.75, "max": 5.25}, "DRV_VINT": {"nom": 3.3, "min": 3.1, "max": 3.6}},
    "nets": {**{n: SIGNAL for n in ("NRST", "ENC_A_RAW", "ENC_B_RAW", *(f"AIN_{c}_RAW" for c in "ABCD"),
                                    *(f"ADS_RAW{i}" for i in range(4)))},
             "CAN_H": [2, 3.4], "CAN_L": [0.5, 2.5], "USB_SHIELD": [0, 0.1]},
    "regulators": {"U3": {"want": [7.1, 8.1]}},
    "leds": {"default": {"min_ma": 1, "max_ma": 10}, **{d: {"cathode_v": [0, 0.4]} for d in ("D9", "D10", "D11", "D12")}},
    # c0_pf is a guess on the high side (Kyocera doesn't state it); gm: STM32F407 datasheet, table 32
    "crystals": {"Y1": {"load_pf": 8, "stray_pf": 4.5, "want": "±15%", "esr_ohm": 500, "c0_pf": 3, "gm_ma_v": 5}},
    "adc": {"VIN_SENSE": {"full_scale": 3.3}, "VM_SENSE": {"full_scale": 3.3}},
    "i2c": {"I2C_SCL": {"mode": "fast", "cb_pf": 50}, "I2C_SDA": {"mode": "fast", "cb_pf": 50}},
    "usb": {"pullup": "internal"},
    "sources": ["VIN_RAW", "VBUS"],
    # J9 and J10: what an encoder and a small add-on board may take. U11: both motors together, with 10 V in: more, and F1 warms up
    "loads": {"+3V3": {"U1": 0.15, "U5": 0.025, "U7": 0.05, "J9": 0.03, "J10": 0.05}, "+3.3VA": {"U10": 0.01},
              # or one motor alone with all of it
              "+7.5V": {"U11": 1.3}, **{f"MOT_{m}": {"J8": 1.3} for m in ("A_P", "A_N", "B_P", "B_N")}, "VBUS": 0},
    "copper": {"temp_rise_c": 20, "feeds": {"GND": "J1", **{f"MOT_{m}": "U11" for m in ("A_P", "A_N", "B_P", "B_N")}}},
    "parts": {**{c: {"ripple_a": 1.33} for c in ("C4", "C6", "C7")}, **{r: {"isat": 2.8, "irms": 3.0} for r in ("L1", "L2")},
              "FB1": {"i_max": 0.5}, "U4": {"vin_max": 5.5, "vdo": 0.5, "iq": 0.0001, "theta_ja": 62.9}, "U11": {"vin_max": 10.8, "vih": 2.0},
              **{f"D{i}": {"if_max": 0.03, "p_max": 0.075} for i in range(7, 13)},
              "J1": {"i_pin": 12}, "J2": {"i_pin": 1}, "J4": {"i_pin": 1.25},
              **{j: {"i_pin": 3} for j in ("J3", "J5", "J6", "J7", "J8", "J9", "J10", "J11")}},
}


# ----------------------------------------------------------------------------- compare
def netlist(sch) -> tuple[dict, dict]:
    """KiCad's own netlist of a schematic: {ref: (value, footprint, {pin number: name})}, {net: {(ref, pin number)}}.
    The server only starts kicad-cli here, so that a fault in its tools can't hide itself."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "netlist.xml"
        cli.output("sch", "export", "netlist", "--format", "kicadxml", "-o", str(out), str(sch))
        root = ElementTree.parse(out).getroot()
    pins = {(p.get("lib"), p.get("part")): {q.get("num"): q.get("name") for q in p.iter("pin")} for p in root.iter("libpart")}
    source = {c.get("ref"): c.find("libsource") for c in root.iter("comp")}
    return ({c.get("ref"): (c.findtext("value"), c.findtext("footprint"),
                            pins.get((source[c.get("ref")].get("lib"), source[c.get("ref")].get("part")), {}))
             for c in root.iter("comp")},
            {n.get("name"): {(x.get("ref"), x.get("pin")) for x in n.iter("node")} for n in root.iter("net")})


def compare(sch) -> tuple[dict, list]:
    """Every part and every pin of the drawn schematic against P, N and NC above: {name here: name in KiCad} and what
    differs, in words. Nothing differs only when each pin is on its own net, with all of its company and nobody else."""
    parts, nets = netlist(sch)
    wrong = [f"{r}: not in the schematic" for r in P if r not in parts] + [f"{r}: not in this script" for r in parts if r not in P]
    if wrong:
        return {}, wrong
    wrong += [f"{r}: drawn as {parts[r][:2]}, wanted {(value, fp)}" for r, (_, value, fp, _) in P.items()
              if parts[r][:2] != (value, fp)]

    def pins(spec):
        ref, x = spec.split(".", 1)
        have = parts[ref][2]
        found = {(ref, x)} if x in have else {(ref, n) for n, name in have.items() if name == x}
        if not found:
            raise KeyError(f"{spec}: {ref} has no such pin")
        return found

    want = {name: set().union(*map(pins, specs)) for name, specs in N.items()}
    alone = set().union(*map(pins, NC))
    names = {}
    for name, w in want.items():
        got = [n for n, have in nets.items() if have & w]
        names[name] = got[0] if got else None
        if len(got) != 1 or nets[got[0]] != w:
            wrong.append(f"{name}: is {sorted((n, sorted(nets[n])) for n in got)}, wanted {sorted(w)}")
    wrong += [f"{r}.{n}: wired to {sorted(have - {(r, n)})}, wanted open" for have in nets.values() for r, n in sorted(have & alone)
              if len(have) > 1]
    every = {(r, n) for r in parts for n in parts[r][2]}
    wrong += [f"{r}.{n}: on no net here and not marked open" for r, n in sorted(every - alone - set().union(*want.values()))]
    return names, wrong


def renamed(intent: dict, names: dict) -> dict:
    """The intent with KiCad's net names in place of the ones used here."""
    out = dict(intent)
    for key in ("rails", "nets", "adc", "i2c", "loads"):
        out[key] = {names[n]: v for n, v in intent[key].items()}
    feeds = {names[n]: ref for n, ref in intent["copper"]["feeds"].items()}
    return {**out, "sources": [names[n] for n in intent["sources"]], "copper": {**intent["copper"], "feeds": feeds}}


# ----------------------------------------------------------------------------- build
def pin_numbers(sheet_file: Path, ref: str) -> dict[str, list[str]]:
    """name or number -> pin numbers of a placed part."""
    out = defaultdict(list)
    for p in SC.get_symbol_pins(str(sheet_file), ref):
        num = p["pin"].rsplit(".", 1)[1]
        out[num].append(num)
        if p.get("name"):
            out[p["name"]].append(num)
    return out


def build(folder: Path = OUT) -> dict:
    if folder.exists():
        shutil.rmtree(folder)
    project.create_project(str(folder), NAME)
    root = folder / f"{NAME}.kicad_sch"
    files = {}
    for i, s in enumerate(SHEETS):
        hierarchy.add_sheet(str(root), s, x_mm=30 + 45 * (i % 4), y_mm=40 + 40 * (i // 4),
                            width_mm=35.56, height_mm=25.4)
        files[s] = folder / f"{s}.kicad_sch"

    # place every part (and every unit) anywhere; the layout step moves them
    count = defaultdict(int)
    for ref, (lib, value, fp, sheet) in P.items():
        k = count[sheet]
        count[sheet] += 1
        x, y = 30 + (k % 8) * 30, 30 + (k // 8) * 30
        info = SC.add_symbol(str(files[sheet]), lib, x, y, value=value, ref=ref, footprint=fp)
        t = S.parse(SC._resolve_symbol(lib, None))
        t = t[0] if isinstance(t[0], list) else t
        units = {int(m) for m in (s[1].rsplit("_", 2)[1] for s in S.find(t, "symbol") if isinstance(s[1], str)
                                   and s[1].count("_") >= 2 and s[1].rsplit("_", 2)[1].isdigit())} - {0}
        for u in sorted(units - {1}):
            SC.add_symbol(str(files[sheet]), lib, x + 12 * u, y, ref=ref, unit=u)

    for refs, fields in FIELDS.items():
        for ref in refs.split():
            for field, value in fields.items():
                SC.set_symbol_field(str(files[P[ref][3]]), ref, field, value)

    # resolve pin names to numbers, then split each net by sheet
    pins_of = {ref: pin_numbers(files[P[ref][3]], ref) for ref in P}

    def resolve(pin):
        ref, x = pin.split(".", 1)
        nums = pins_of[ref].get(x)
        if not nums:
            raise KeyError(f"{pin}: no pin {x!r} on {ref} ({P[ref][0]})")
        return [f"{ref}.{n}" for n in dict.fromkeys(nums)]

    used = set()
    per_sheet = {s: {"nets": defaultdict(list), "power": defaultdict(list), "nc": [], "globals": []} for s in SHEETS}
    for name, pins in N.items():
        for p in pins:
            for q in resolve(p):
                if q in used:
                    raise ValueError(f"{q} is on two nets (second: {name})")
                used.add(q)
                s = P[q.split(".")[0]][3]
                (per_sheet[s]["power"] if name in POWER else per_sheet[s]["nets"])[name].append(q)
    for p in NC:
        for q in resolve(p):
            used.add(q)
            per_sheet[P[q.split(".")[0]][3]]["nc"].append(q)
    # every pin accounted for
    left = [f"{ref}.{n}" for ref in P for n in {v for vs in pins_of[ref].values() for v in vs}
            if f"{ref}.{n}" not in used and not ref.startswith("H")]
    if left:
        raise ValueError(f"pins on no net and not marked NC: {sorted(left)}")

    # nets on more than one sheet: a global label on one pin per sheet
    sheets_of = defaultdict(set)
    for s, d in per_sheet.items():
        for name in d["nets"]:
            sheets_of[name].add(s)
    report = {}
    for s in SHEETS:
        d = per_sheet[s]
        nets = {}
        for name, pins in d["nets"].items():
            if len(sheets_of[name]) > 1:
                SC.label_pin(str(files[s]), pins[0], name, kind="global")
            if len(pins) > 1:
                nets[name] = pins
            elif len(sheets_of[name]) == 1:
                raise ValueError(f"net {name} has one pin: {pins}")
        report[s] = sch_autoplace.auto_layout_schematic(str(files[s]), nets, dict(d["power"]), d["nc"], **SHEETS[s])
    for pin, _why in PWR_FLAGS:
        SC.add_power_flag(str(files[P[pin.split(".")[0]][3]]), resolve(pin)[0])
    names, wrong = compare(root)
    if wrong:
        raise ValueError("the schematic is not what this script asks for:\n" + "\n".join(wrong))
    (folder / "intent.json").write_text(json.dumps(renamed(INTENT, names), indent=2, ensure_ascii=False), encoding="utf-8")
    return {s: {k: v for k, v in r.items() if k in ("placed", "blocks", "paper", "wires", "labels")}
            for s, r in report.items()}


if __name__ == "__main__":
    print(json.dumps(build(), indent=1))
    print(len(P), "parts")
