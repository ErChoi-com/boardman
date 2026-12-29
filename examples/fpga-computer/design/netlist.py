"""The FPGA computer's netlist, in the text form design_from_netlist reads. The FPGA's signals are kept apart from its
balls (pins.json), so that the balls can be chosen again from the placement."""
import json
import re
from pathlib import Path

HERE = Path(__file__).parent
PARTS = r'''
@power
J1 Connector:USB_C_Receptacle_USB2.0_16P USB-C Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12 MPN=TYPE-C-31-M-12
F1 F 2A 1812 MPN=MF-MSMF200
D1 TVS SMF6.0CA Diode_SMD:D_SMF MPN=SMF6.0CA
D2 Power_Protection:USBLC6-2SC6 USBLC6-2SC6 -
R1-R2 R 5.1k 0402
C1-C2 C "22u 16V" 0805
U1 Regulator_Linear:TPS7A20xxxDBV TPS7A2033PDBV - MPN=TPS7A2033PDBVR
C3-C4 C "1u 16V" 0402
U2 Regulator_Switching:TLV62569DBV TLV62569DBV - MPN=TLV62569DBVR
L1 L 2.2u Inductor_SMD:L_1008_2520Metric MPN=DFE252012F-2R2M
C5 C "10u 16V" 0603
C6 C "22u 10V" 0805
C8 C "6.8p 50V" 0402
R3 R 453k 0402
R4 R 100k 0402
R5 R 100k 0402
U3 Regulator_Switching:TLV62569DBV TLV62569DBV - MPN=TLV62569DBVR
L2 L 2.2u Inductor_SMD:L_1008_2520Metric MPN=DFE252012F-2R2M
C9 C "10u 16V" 0603
C10-C11 C "22u 10V" 0805
C12 C "6.8p 50V" 0402
R6 R 100k 0402
R7 R 100k 0402
R8 R 100k 0402
U4 Regulator_Linear:TPS7A20xxxDBV TPS7A2033PDBV - MPN=TPS7A2033PDBVR
C13-C14 C "1u 16V" 0402
R9 R 100k 0402
@mcu
U5 MCU_ST_STM32F0:STM32F072CBUx STM32F072CBU6 -
C15-C18 C "100n 16V" 0402
C19 C "4.7u 10V" 0603
C20 C "1u 16V" 0402
C21 C "100n 16V" 0402
R10 R 10k 0402
SW1 SW BOOT Button_Switch_SMD:SW_SPST_B3U-1000P
SW2 SW RESET Button_Switch_SMD:SW_SPST_B3U-1000P
SW3 SW A Button_Switch_SMD:SW_SPST_B3U-1000P
SW4 SW B Button_Switch_SMD:SW_SPST_B3U-1000P
R11-R16 R 10k 0402
C22 C "1u 16V" 0402
C23 C "10n 50V" 0402
R50-R51 R 10k 0402
C60 C "10n 50V" 0402
D3 LED green 0402
R17 R 680 0402
J2 Connector_Generic_MountingPin:Conn_01x04_MountingPin SWD Connector_JST:JST_SH_SM04B-SRSS-TB_1x04-1MP_P1.00mm_Horizontal
@fpga
U6 FPGA_Lattice:ICE40HX8K-BG121 ICE40HX8K-BG121 -
U7 Memory_Flash:W25Q128JVS W25Q128JVSIQ -
Y1 Oscillator:SG-210STF 25MHz Oscillator:Oscillator_SMD_SeikoEpson_SG210-4Pin_2.5x2.0mm
C24-C35 C "100n 16V" 0402
C36-C37 C "4.7u 10V" 0603
C38 C "4.7u 10V" 0603
C39 C "1u 16V" 0402
R18-R19 R 100 0402
C40-C41 C "4.7u 6.3V" 0402
C42-C43 C "100n 16V" 0402
C44-C45 C "100n 16V" 0402
R20-R24 R 10k 0402
R25 R 33 0402
D4-D6 LED green 0402
R26-R28 R 680 0402
J3 Connector_Generic:Conn_02x05_Odd_Even EXPANSION Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical_SMD
@memory
U8 Memory_RAM:MT48LC16M16A2P MT48LC16M16A2P-6A -
C46-C52 C "100n 16V" 0402
C53 C "4.7u 10V" 0603
R29 R 33 0402
R30 R 10k 0402
@video
U9 Video:TFP410PAP TFP410PAP -
U10 fpga_computer_lib:TPD12S016PW TPD12S016PWR Package_SO:TSSOP-24_4.4x7.8mm_P0.65mm
U14-U15 Power_Protection:TPD4E05U06DQA TPD4E05U06DQA -
J4 Connector:HDMI_A_1.4 HDMI Connector_Video:HDMI_A_Amphenol_10029449-x01xLF_Horizontal MPN=10029449-111RLF
FB1-FB3 FB "120R 1A" 0603
C54-C59 C "100n 16V" 0402
C61-C63 C "4.7u 10V" 0603
R52-R54 R 0.47 0402
R31 R 510 0402
R32 R 4.7k 0402
R33 R 10k 0402
R34 R 33 0402
R49 R 100k 0402
C64-C66 C "100n 16V" 0402
@usb_host
U11 Interface_USB:USB3343 USB3343-CP -
Y2 Y4 26MHz X3225
C67-C68 C "12p 50V" 0402
C69-C70 C "1u 16V" 0402
C71 C "100n 16V" 0402
C72 C "1u 16V" 0402
R35 R 8.06k 0402
R36 R 20k 0402
R37 R 10k 0402
U12 Power_Management:TPS2051CDBV TPS2051CDBV -
C73 C "100n 16V" 0402
C74 CP "150u 16V" Capacitor_Tantalum_SMD:CP_EIA-7343-31_Kemet-D
R38 R 10k 0402
R39 R 100k 0402
D7 Power_Protection:USBLC6-2SC6 USBLC6-2SC6 -
J5 Connector:USB_A USB-A Connector_USB:USB_A_TE_292303-7_Horizontal MPN=292303-7
@audio_sd
U13 Audio:PCM5102A PCM5102A -
C75-C78 C "100n 16V" 0402
C79 C "10u 10V" 0603
C80-C81 C "2.2u 10V" 0402
C82 C "1u 16V" 0402
R40-R41 R 470 0402
C83-C84 C "2.2n 50V" 0402
R42 R 100k 0402
J6 Connector_Audio:AudioJack3 LINE Connector_Audio:Jack_3.5mm_CUI_SJ-3523-SMT_Horizontal MPN=SJ-3523-SMT
J7 Connector:Micro_SD_Card_Det_Hirose_DM3AT microSD Connector_Card:microSD_HC_Hirose_DM3D-SF MPN=DM3D-SF
R43-R47 R 47k 0402
R48 R 10k 0402
C85 C "100n 16V" 0402
C86 C "10u 10V" 0603
H1-H4 MH M2 MountingHole:MountingHole_2.2mm_M2
'''
NETS = r'''
VBUS_IN: J1.VBUS F1.1 D2.5
+5V: F1.2 D1.A1 C1.1 C2.1 U1.IN U1.EN C3.1 U2.VIN C5.1 U3.VIN C9.1 U4.IN C13.1 U12.IN C73.1 U11.VBAT C70.1 U10.VCC5V C65.1
GND: D1.A2 J1.GND J1.SHIELD D2.2
CC1: J1.CC1 R1.1 U5.PA3
CC2: J1.CC2 R2.1 U5.PB0
GND: R1.2 R2.2
USB_D+: J1.D+ D2.1 D2.6 U5.PA12
USB_D-: J1.D- D2.3 D2.4 U5.PA11
+3V3_AON: U1.OUT C4.1 U5.VDD U5.VDDA U5.VDDIO2 U5.VBAT C15.1 C16.1 C17.1 C18.1 C19.1 C20.1 J2.2 SW1.1 R14.1 R15.1
GND: U1.GND C1.2 C2.2 C3.2 C4.2 C5.2 C9.2 C13.2 C73.2 C70.2 C65.2 C15.2 C16.2 C17.2 C18.2 C19.2 C20.2 U5.VSS U5.VSSA J2.1 J2.MP
SW_3V3: U2.SW L1.1
+3V3: L1.2 C6.1 R3.1 C8.1
FB_3V3: U2.FB R3.2 C8.2 R4.1
EN_3V3: U2.EN R5.1 U5.PB2
SW_1V2: U3.SW L2.1
+1V2: L2.2 C10.1 C11.1 R6.1 C12.1
FB_1V2: U3.FB R6.2 C12.2 R7.1
EN_1V2: U3.EN R8.1 U5.PB10
+3.3VA: U4.OUT C14.1
EN_3V3A: U4.EN R9.1 U5.PB11
GND: U2.GND U3.GND U4.GND C6.2 C10.2 C11.2 C14.2 R4.2 R5.2 R7.2 R8.2 R9.2
'''


# the pin each capacitor belongs at, by number: drawn there and placed there
NEAR = dict(zip(range(1, 24), "D1.A1 D1.A1 U1.IN U1.OUT U2.VIN L1.2 - U2.FB U3.VIN L2.2 L2.2 U3.FB U4.IN U4.OUT U5.48 U5.24 U5.36 U5.1 U5.24 U5.9 U5.NRST U5.PA0 U5.PA1".split())) | \
    dict(zip(range(24, 60), """U6.D4 U6.D8 U6.H4 U6.H8 U6.F8 U6.D6 U6.H6 U6.E4 U6.G4 U6.C10 U6.L11 U6.VCC_SPI U6.H6 U6.D6 U6.D4 U6.D8 U6.VCCPLL0 U6.VCCPLL1
    U6.VCCPLL0 U6.VCCPLL1 U7.VCC Y1.Vcc U8.1 U8.3 U8.9 U8.14 U8.27 U8.43 U8.49 U8.1 U9.1 U9.12 U9.33 U9.23 U9.29 U9.PVDD""".split())) | \
    dict(zip(range(60, 87), """U5.PB1 U9.1 U9.23 U9.PVDD U10.VCCA U10.VCC5V U10.5V_OUT Y2.1 Y2.3 U11.VDD33 U11.VBAT U11.VDDIO U11.VDD18 U12.IN U12.OUT U13.AVDD
    U13.CPVDD U13.DVDD U13.LDOO U13.AVDD U13.CAPP U13.VNEG U13.LDOO - - J7.VDD J7.VDD""".split()))


def _near(parts: str) -> str:
    out = []
    for line in parts.splitlines():
        m = re.match(r"C(\d+)(?:-C(\d+))? (.*)", line)
        for i in range(int(m[1]), int(m[2] or m[1]) + 1) if m else ():
            at = NEAR.get(i, "-")
            out.append(f"C{i} {m[3]}" + (f" NEAR={at}" if at != "-" else ""))
        if not m:
            out.append(line)
    return "\n".join(out)


def netlist(pins: dict[str, str]) -> str:
    """pins: {FPGA signal: ball}."""
    ball = {n: f"U6.{b}" for n, b in pins.items()}
    n: dict[str, list[str]] = {}

    def net(name, *at):
        n.setdefault(name, []).extend(at)

    def caps(rail, first, last, kind="C"):
        for i in range(first, last + 1):
            net(rail, f"{kind}{i}.1")
            net("GND", f"{kind}{i}.2")
    for line in NETS.splitlines():
        if ":" in line and "~" not in line:
            a, b = line.split(":", 1)
            net(a.strip(), *b.split())
    # rails watched by the microcontroller, halved
    net("+5V", "R10.1"); net("SENSE_5V", "R10.2", "R11.1", "U5.PA0", "C22.1"); net("GND", "R11.2", "C22.2")
    net("+3V3", "R12.1"); net("SENSE_3V3", "R12.2", "R13.1", "U5.PA1", "C23.1"); net("GND", "R13.2", "C23.2")
    net("+1V2", "U5.PA2")
    net("+3.3VA", "R50.1"); net("SENSE_3V3A", "R50.2", "R51.1", "U5.PB1", "C60.1"); net("GND", "R51.2", "C60.2")
    # buttons, boot, reset, light, debug
    net("BOOT0", "U5.BOOT0", "SW1.2", "R16.1"); net("GND", "R16.2")
    net("NRST", "U5.NRST", "SW2.1", "C21.1"); net("GND", "SW2.2", "C21.2")
    net("BTN_A", "U5.PC13", "SW3.1", "R14.2"); net("BTN_B", "U5.PC14", "SW4.1", "R15.2"); net("GND", "SW3.2", "SW4.2")
    net("LED_MCU", "U5.PB8", "D3.A"); net("LED_MCU_K", "D3.K", "R17.1"); net("GND", "R17.2")
    net("SWDIO", "U5.PA13", "J2.3"); net("SWCLK", "U5.PA14", "J2.4")
    # FPGA supplies
    net("+1V2", "U6.VCC", "R18.1", "R19.1"); caps("+1V2", 24, 27); caps("+1V2", 38, 39)
    for i, (r, big, small) in enumerate((("R18", "C40", "C42"), ("R19", "C41", "C43"))):
        net(f"VCCPLL{i}", f"{r}.2", f"{big}.1", f"{small}.1", f"U6.VCCPLL{i}")
        net(f"GNDPLL{i}", f"{big}.2", f"{small}.2", f"U6.GNDPLL{i}")
    net("+3V3", *(f"U6.VCCIO_{i}" for i in range(4)), "U6.VCC_SPI", "U6.VPP_2V5"); caps("+3V3", 28, 35); caps("+3V3", 36, 37)
    net("GND", "U6.GND")
    # configuration: flash, FPGA and microcontroller share one SPI bus
    net("+3V3", "U7.VCC", "C44.1", "R20.1", "R21.1", "R22.1", "R23.1", "R24.1", "U7.3", "U7.7"); net("GND", "U7.GND", "C44.2")
    net("CFG_SS", "R20.2", "U7.1", ball["CFG_SS"], "U5.PA4"); net("CFG_SCK", "U7.CLK", ball["CFG_SCK"], "U5.PA5")
    net("CFG_MISO", "U7.2", ball["CFG_MISO"], "U5.PA6"); net("CFG_MOSI", "U7.5", ball["CFG_MOSI"], "U5.PA7")
    net("CRESET", "R21.2", "U6.~{CRESET}", "U5.PA15"); net("CDONE", "R22.2", "U6.CDONE", "U5.PB3")
    net("UART_RX", "R23.2", ball["UART_RX"], "U5.PA9"); net("UART_TX", "R24.2", ball["UART_TX"], "U5.PA10")
    net("FPGA_IRQ", ball["FPGA_IRQ"], "U5.PF0")
    net("+3V3", "Y1.Vcc", "Y1.1", "C45.1"); net("GND", "Y1.GND", "C45.2"); net("OSC_OUT", "Y1.OUT", "R25.1")
    net("CLK25", "R25.2", ball["CLK25"])
    for i, (d, r) in enumerate((("D4", "R26"), ("D5", "R27"), ("D6", "R28"))):
        net(f"LED{i}", ball[f"LED{i}"], f"{d}.A"); net(f"LED{i}_K", f"{d}.K", f"{r}.1"); net("GND", f"{r}.2")
    net("+3V3", "J3.1"); net("+5V", "J3.2"); net("GND", "J3.3", "J3.10")
    for i, p in enumerate((4, 5, 6, 7, 8, 9)):
        if f"EXP{i}" in ball:
            net(f"EXP{i}", ball[f"EXP{i}"], f"J3.{p}")
        else:
            net("GND", f"J3.{p}")
    # SDRAM
    net("+3V3", "U8.VDD", "U8.VDDQ"); net("GND", "U8.VSS", "U8.VSSQ"); caps("+3V3", 46, 53)
    for i in range(16):
        net(f"SD_DQ{i}", f"U8.DQ{i}", ball[f"SD_DQ{i}"])
    for i in range(13):
        net(f"SD_A{i}", f"U8.A{i}", ball[f"SD_A{i}"])
    for s, q in (("BA0", "BA0"), ("BA1", "BA1"), ("RAS", "RAS"), ("CAS", "CAS"), ("WE", "WE"), ("CS", "CS"), ("DQML", "DQML"),
                 ("DQMH", "DQMH"), ("CKE", "CKE")):
        net(f"SD_{s}", f"U8.{q}", ball[f"SD_{s}"])
    net("SD_CKE", "R30.1"); net("GND", "R30.2")     # off until the FPGA runs
    net("SD_CLK_R", ball["SD_CLK"], "R29.1"); net("SD_CLK", "R29.2", "U8.CLK")
    # video
    for i in range(12):
        net(f"DVI_D{i}", f"U9.DATA{i}", ball[f"DVI_D{i}"])
    for s, q in (("DE", "DE"), ("HS", "HSYNC"), ("VS", "VSYNC")):
        net(f"DVI_{s}", f"U9.{q}", ball[f"DVI_{s}"])
    net("DVI_CLK_R", ball["DVI_CLK"], "R34.1"); net("DVI_CLK", "R34.2", "U9.IDCK+")
    net("GND", "U9.IDCK-", *(f"U9.DATA{i}" for i in range(12, 24)), "U9.ISEL/~RST", "U9.BSEL/SCL", "U9.DKEN", "U9.RESERVED",
        "U9.DGND", "U9.PGND", "U9.TGND", "U9.EP")
    net("+3V3", "FB1.1", "FB2.1", "FB3.1", "R32.1")
    for i in range(3):      # a little resistance after each ferrite: without it, it and the capacitors ring at 130 kHz
        net(f"FB{i + 1}_R", f"FB{i + 1}.2", f"R{52 + i}.1")
    net("DVDD", "R52.2", "U9.DVDD", "U9.VREF", "U9.EDGE/HTPLG", "U9.DSEL/SDA"); caps("DVDD", 54, 56); caps("DVDD", 61, 61)
    net("TVDD", "R53.2", "U9.TVDD", "R31.1"); caps("TVDD", 57, 58); caps("TVDD", 62, 62); net("TFADJ", "R31.2", "U9.TFADJ")
    net("PVDD", "R54.2", "U9.PVDD"); caps("PVDD", 59, 59); caps("PVDD", 63, 63)
    net("DVI_MSEN", "R32.2", "U9.MSEN/PO1", "U5.PA8"); net("DVI_PD", "U9.~PD", "U5.PB15", "R33.1"); net("GND", "R33.2")
    # each pair runs through its ESD part: pins 1 and 10, 2 and 9, 4 and 7, 5 and 6 face each other
    for t, h, u, a, b in (("TX2", "D2", "U14", (1, 10), (2, 9)), ("TX1", "D1", "U14", (4, 7), (5, 6)),
                          ("TX0", "D0", "U15", (1, 10), (2, 9)), ("TXC", "CK", "U15", (4, 7), (5, 6))):
        net(f"HDMI_{h}+", f"U9.{t}+", *(f"{u}.{k}" for k in a), f"J4.{h}+")
        net(f"HDMI_{h}-", f"U9.{t}-", *(f"{u}.{k}" for k in b), f"J4.{h}-")
    net("GND", "U14.3", "U14.8", "U15.3", "U15.8")
    net("+3V3", "U10.VCCA", "C64.1"); net("GND", "U10.GND", "C64.2", "C66.2", "J4.D2S", "J4.D1S", "J4.D0S", "J4.CKS", "J4.GND", "J4.SH")
    net("+5V_HDMI", "U10.5V_OUT", "C66.1", "J4.+5V")
    net("DDC_SCL", "U10.SCL_A", "U5.PB6"); net("DDC_SDA", "U10.SDA_A", "U5.PB7"); net("HDMI_HPD", "U10.HPD_A", "U5.PB5")
    net("HDMI_EN", "U10.LS_OE", "U10.CT_HPD", "U5.PB4", "R49.1"); net("GND", "R49.2")
    net("HDMI_CEC_MCU", "U10.CEC_A", "U5.PF1"); net("HDMI_CEC", "U10.CEC_B", "J4.CEC"); net("HDMI_SCL", "U10.SCL_B", "J4.SCL")
    net("HDMI_SDA", "U10.SDA_B", "J4.SDA"); net("HDMI_HPD_C", "U10.HPD_B", "J4.HPD/HEAC-")
    # USB host
    for i in range(8):
        net(f"ULPI_D{i}", f"U11.DATA{i}", ball[f"ULPI_D{i}"])
    for s in ("DIR", "NXT", "STP"):
        net(f"ULPI_{s}", f"U11.{s}", ball[f"ULPI_{s}"])
    net("ULPI_CLK", "U11.CLKOUT", ball["ULPI_CLK"]); net("+3V3", "U11.VDDIO", "C71.1"); net("GND", "C71.2", "U11.GND", "U11.ID")
    net("PHY_VDD33", "U11.VDD33", "C69.1"); net("GND", "C69.2"); net("PHY_VDD18", "U11.VDD18", "C72.1"); net("GND", "C72.2")
    net("PHY_RBIAS", "U11.RBIAS", "R35.1"); net("GND", "R35.2"); net("PHY_XI", "U11.REFCLK/XI", "Y2.1", "C67.1")
    net("PHY_XO", "U11.XO", "Y2.3", "C68.1"); net("GND", "C67.2", "C68.2", "Y2.2", "Y2.4")
    net("PHY_VBUS", "U11.VBUS", "R36.1"); net("PHY_RESET", "U11.~{RESETB}", "U5.PB14", "R37.1"); net("GND", "R37.2")
    net("VBUS_HOST", "R36.2", "U12.OUT", "C74.1", "J5.VBUS", "D7.5"); net("GND", "C74.2", "D7.2", "J5.GND", "J5.SH", "U12.GND")
    net("HOST_FAULT", "U12.~{FLT}", "R38.1", "U5.PB13"); net("+3V3_AON", "R38.2"); net("HOST_EN", "U12.EN", "U5.PB12", "R39.1")
    net("GND", "R39.2")
    # the ESD part's two channels are alike: this way round the pair leaves the chip without crossing
    net("HOST_D+", "U11.DP", "D7.3", "D7.4", "J5.D+"); net("HOST_D-", "U11.DM", "D7.1", "D7.6", "J5.D-")
    # audio
    net("+3.3VA", "U13.AVDD", "U13.CPVDD", "U13.DVDD", "C75.1", "C76.1", "C77.1", "C79.1")
    net("GND", "C75.2", "C76.2", "C77.2", "C79.2", "U13.AGND", "U13.DGND", "U13.CPGND", "U13.SCK", "U13.DEMP", "U13.FLT", "U13.FMT")
    net("DAC_CAPP", "U13.CAPP", "C80.1"); net("DAC_CAPM", "U13.CAPM", "C80.2"); net("DAC_VNEG", "U13.VNEG", "C81.1"); net("GND", "C81.2")
    net("DAC_LDOO", "U13.LDOO", "C82.1", "C78.1"); net("GND", "C82.2", "C78.2")
    for s in ("BCK", "DIN", "LRCK"):
        net(f"I2S_{s}", f"U13.{s}", ball[f"I2S_{s}"])
    net("DAC_UNMUTE", "U13.XSMT", "U5.PB9", "R42.1"); net("GND", "R42.2")
    for ch, r, c, j in (("L", "R40", "C83", "T"), ("R", "R41", "C84", "R")):
        net(f"DAC_{ch}", f"U13.OUT{ch}", f"{r}.1"); net(f"LINE_{ch}", f"{r}.2", f"{c}.1", f"J6.{j}"); net("GND", f"{c}.2")
    net("GND", "J6.S")
    # SD card
    net("+3V3", "J7.VDD", "C85.1", "C86.1", *(f"R{i}.1" for i in range(43, 48))); net("GND", "J7.VSS", "J7.SHIELD", "C85.2", "C86.2", "J7.9")
    for i, (s, q) in enumerate((("DAT0", "DAT0"), ("DAT1", "DAT1"), ("DAT2", "DAT2"), ("DAT3", "DAT3/CD"), ("CMD", "CMD"))):
        net(f"CARD_{s}", f"J7.{q}", f"R{43 + i}.2", ball[f"CARD_{s}"])
    net("CARD_CLK", "J7.CLK", ball["CARD_CLK"]); net("CARD_DET", "J7.10", "R48.1", "U5.PC15"); net("+3V3_AON", "R48.2")
    nc = ["J1.SBU1", "J1.SBU2", "U1.NC", "U4.NC", "U6.VPP_FAST", "U9.CTL3/A3/DK3", "U9.CTL2/A2/DK2", "U9.CTL1/A1/DK1", "U9.49",
          "J4.UTILITY/HEAC+", "U8.40", *(f"U10.{i}" for i in (15, 16, 17, 18, 20, 21, 22, 23))]
    text = _near(PARTS) + "\n" + "\n".join(f"{k}: {' '.join(v)}" for k, v in n.items() if v) + "\nNC: " + " ".join(nc)
    return text + "\nintent " + json.dumps(json.loads((HERE / "intent.json").read_text())) + "\n"


SIGNALS = ([f"SD_DQ{i}" for i in range(16)] + [f"SD_A{i}" for i in range(13)]
           + [f"SD_{s}" for s in ("BA0", "BA1", "RAS", "CAS", "WE", "CS", "DQML", "DQMH", "CKE", "CLK")]
           + [f"DVI_D{i}" for i in range(12)] + ["DVI_DE", "DVI_HS", "DVI_VS", "DVI_CLK"]
           + [f"ULPI_D{i}" for i in range(8)] + ["ULPI_DIR", "ULPI_NXT", "ULPI_STP", "ULPI_CLK"]
           + ["I2S_BCK", "I2S_DIN", "I2S_LRCK", "CARD_CLK", "CARD_CMD"] + [f"CARD_DAT{i}" for i in range(4)]
           + ["UART_RX", "UART_TX", "FPGA_IRQ", "CLK25", "LED0", "LED1", "LED2"] + [f"EXP{i}" for i in range(6)])
FIXED = {"CFG_SS": "K10", "CFG_SCK": "L10", "CFG_MISO": "J9", "CFG_MOSI": "K9"}
