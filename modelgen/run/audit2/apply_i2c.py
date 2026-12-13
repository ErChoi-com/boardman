"""Write i2c_audited.json and apply verified/secondary values to renode_classes.json."""
import json, sys
AUD, CAT = sys.argv[1], sys.argv[2]
TI = "https://www.ti.com/lit/ds/symlink/"
ST = "https://www.st.com/resource/en/datasheet/"
def s(pin, add, aliases=()):
    d = {"pin": pin, "add": add}
    if aliases: d["aliases"] = list(aliases)
    return d
def e(base, straps, src, conf, aliases=(), variants=None, table=None, note=None):
    d = {"i2c_base": base, "straps": straps, "pin_aliases": list(aliases), "source": src, "confidence": conf}
    if variants is not None: d["variants"] = variants
    if table is not None: d["table"] = table
    if note: d["note"] = note
    return d
def unv(src, note):
    return {"i2c_base": None, "straps": [], "pin_aliases": [], "source": src, "confidence": "unverified", "note": note}
GV = {"GND": 0, "VCC": 1}
A = {
 "I2C.BMA180": e(0x40, [s("SDO", GV)], "Bosch BST-BMA180-DS000-07 sec. I2C interface: 'either 40h for SDO-connection to VSS or 41h ... VDDIO' (electrokit mirror)", "verified", note="swarm said fixed/no straps: wrong"),
 "I2C.BMC050": unv("chipsmall partial copy of BST-BMC050-DS000", "address table not in the copy read"),
 "I2C.BME280": e(0x76, [s("SDO", GV)], "Bosch BST-BME280-DS002 5.2 I2C: SDO GND 0x76 / VDDIO 0x77 (sparkfun mirror)", "verified"),
 "I2C.LC709205F": e(0x0B, [], "onsemi LC709205F-D 'Slave Address: 0001011'", "verified"),
 "I2C.LM95245": e(0, [s("A0", {"GND": 0x18, "VCC": 0x4C})], TI + "lm95245.pdf SNIS148G 'SMBus INTERFACE' address table", "verified", aliases=["OS/A0"],
     variants=[{"re": "^LM95245CIMMX?(?![X1])", "add": 0}, {"re": "^LM95245CIMMX?1", "add": 1}],
     table={"A0": {"Low": {"CIMM": 0x18, "CIMM-1": 0x19}, "Mid-Supply": {"CIMM": 0x29, "CIMM-1": 0x29}, "High": {"CIMM": 0x4C, "CIMM-1": 0x4D}}},
     note="3-level, non-additive: encoded as base 0 + full address per level; mid-supply not detectable -> I2C_ADDR field"),
 "I2C.MB85RC1MTHi": e(0x51, [s("A2", {"GND": 0, "VCC": 4}), s("A1", {"GND": 0, "VCC": 2})], "Fujitsu DS501-00027-4v0-E 'Device Address Word': 1010 A2 A1 A16 R/W (TI e2e mirror); Renode MB85RC1MT.cs Hi = addr16 true", "verified",
     note="Hi/Lo are the A16 page relays of one chip, not separate parts; Renode class still needs the mb85rc1mt ctor param"),
 "I2C.MB85RC1MTLo": e(0x50, [s("A2", {"GND": 0, "VCC": 4}), s("A1", {"GND": 0, "VCC": 2})], "as MB85RC1MTHi; Lo = addr16 false (A16=0)", "verified"),
 "I2C.MB85RC1MTI2CRelay": unv("Renode MB85RC1MT.cs", "address depends on the addr16 ctor param: use the Lo/Hi classes"),
 "I2C.PCA9548": e(0x70, [s("A0", GV), s("A1", {"GND": 0, "VCC": 2}), s("A2", {"GND": 0, "VCC": 4})], TI + "pca9548a.pdf 8.6.1 Figure 8-4 '1 1 1 0 A2 A1 A0'", "verified"),
 "I2C.SHT21": e(0x40, [], "Sensirion SHT21 datasheet 5.3: 7-bit address '1000'000'", "verified"),
 "I2C.SHT45": e(0x44, [], "Sensirion SHT4x datasheet v7.3 Table 11 nomenclature: 8th char A=0x44, B=0x45, C=0x46", "verified",
     variants=[{"re": "^SHT45A", "add": 0}, {"re": "^SHT45B", "add": 1}, {"re": "^SHT45C", "add": 2}], note="address set by part number, not a pin"),
 "I2C.TAS2572": unv(TI + "tas2572.pdf (7-page product-preview copy)", "AD1/AD2 pins confirmed, address table absent"),
 "I2C.TCA6416": e(0x20, [s("ADDR", GV)], TI + "tca6416a.pdf 8.6.1 Table 8-3 'Address Reference' 0x20/0x21", "verified"),
 "Input.AR1021": unv("Linux DT binding example only", "no datasheet read"),
 "Input.FT5336": e(0x38, [], "secondary: Rust ft5336 driver; FocalTech datasheet not read", "secondary"),
 "Input.FT5x06": e(0x38, [], "FocalTech FT5x06 datasheet v0.4 Table 2-1: A[6:4]=011, A[3:0]=I2CCON[7:4] (firmware-set); 0x38 is the common default (drivers)", "secondary"),
 "Input.FusionF0710A": unv("none", "no datasheet located"),
 "Memory.GenericI2cEeprom": unv("24xx convention", "generic model; address pins differ by density (24LC16 A0-A2 not connected): leave to I2C_ADDR"),
 "Sensors.ADXL345": e(0, [s("ALTADDRESS", {"GND": 0x53, "VCC": 0x1D}, ["SDO", "ADDR"])], "ADI ADXL345 Rev A, Serial Communications/I2C p.17: ALT ADDRESS high 0x1D, grounded 0x53", "verified", aliases=["SDO", "ADDR"],
     table={"ALT ADDRESS": {"GND": 0x53, "VCC": 0x1D}}, note="encoding base 0 + full addresses is correct (swarm agrees)"),
 "Sensors.ADXL372": e(0x1D, [s("MISO", {"GND": 0, "VCC": 0x36}, ["SDO"])], "ADI ADXL372 Rev B, I2C section: 'MISO pin low ... 0x1D ... 0x53 by pulling the MISO pin high' (chipdip mirror)", "verified"),
 "Sensors.AK09916": e(0x0C, [], "AKM AK09916 015007392-E-02 10.1.1.4 'The slave address of AK09916 is 0Ch'", "verified"),
 "Sensors.AK09918": e(0x0C, [], "AKM AK09918 016014242-E-00 10.1.1.4 (swarm quote; not re-read)", "secondary"),
 "Sensors.AS6221": e(0x48, [s("ADD0", {"GND": 0, "VCC": 1, "SDA": 2, "SCL": 3}), s("ADD1", {"GND": 0, "VCC": 0, "SCL": -4})], "ams AS6221 DS000751 v3-00 6.3.3 Figure 28", "verified",
     table={"ADD1=SCL": "0x44+ADD0", "ADD1=VSS or pull-up": "0x48+ADD0", "ADD0": {"VSS": 0, "VDD": 1, "SDA": 2, "SCL": 3}}, note="ADD1 encoded additively with SCL = -4; ALERT net shared with an MCU pin is not a level -> I2C_ADDR"),
 "Sensors.ArduCAMMini2MPPlus": e(0x30, [], "OmniVision OV2640 DS v1.6 p.18 'slave addresses are 60 for write and 61 for read' (board inference)", "secondary"),
 "Sensors.BMP180": e(0x77, [], "Bosch BST-BMP180 5.2 Table 7: 0xEE/0xEF", "verified"),
 "Sensors.HS3001": e(0x44, [], "Renesas HS3xxx R36DS0045 7.2 'default I2C address is 44HEX'", "verified"),
 "Sensors.HiMaxHM01B0": e(0x24, [], "Himax HM01B0 V05 7.1 'The address of the sensor is 0x24'", "verified"),
 "Sensors.ICM20948": e(0x68, [s("AD0", GV)], "TDK DS-000189 v1.3: 'slave address ... b110100X', AD0 sets LSB", "verified"),
 "Sensors.ICP_101xx": e(0x63, [], "TDK DS-000186 Table 12: 0x63", "verified"),
 "Sensors.IIS2MDC": e(0x1E, [], ST + "iis2mdc.pdf Table 21 SAD 0011110", "verified"),
 "Sensors.INA228": e(0x40, [s("A0", {"GND": 0, "VCC": 1, "SDA": 2, "SCL": 3}), s("A1", {"GND": 0, "VCC": 4, "SDA": 8, "SCL": 12})], TI + "ina228.pdf SLYS021A 7.5.1 Table 7-2", "verified",
     note="recorded values were right; swarm (i2c_6) had A0/A1 swapped"),
 "Sensors.LIS2DS12": e(0x1E, [s("SA0", {"GND": 0, "VCC": -1})], ST + "lis2ds12.pdf DocID027753 Rev 7 6.1.1: 'SA0/SDO ... supply voltage, the address is 0011101b, otherwise ... ground ... 0011110b'", "verified",
     note="inverted SA0: recorded base 0x1D / VCC +1 was WRONG"),
 "Sensors.LIS2DW12": e(0x18, [s("SA0", GV)], ST + "lis2dw12.pdf 6.1.1 + Table 16", "verified"),
 "Sensors.LPS25HB": e(0x5C, [s("SA0", GV)], ST + "lps25hb.pdf 5.2.1 + Table 12", "verified"),
 "Sensors.LSM303DLHC_Accelerometer": e(0x19, [], ST + "lsm303dlhc.pdf 5.1.2: '7-bit slave address is 0011001b'", "verified"),
 "Sensors.LSM303DLHC_Gyroscope": e(0x1E, [], ST + "lsm303dlhc.pdf 5.1.3: magnetic '0011110xb'", "verified", note="Renode class models the magnetometer despite its name"),
 "Sensors.LSM6DSO_IMU": e(0x6A, [s("SA0", GV)], ST + "lsm6dso.pdf 6.1.1 + Table 10", "verified"),
 "Sensors.LSM9DS1_IMU": e(0x6A, [s("SDOAG", GV)], ST + "lsm9ds1.pdf Table 19", "verified"),
 "Sensors.LSM9DS1_Magnetic": e(0x1C, [s("SDOM", {"GND": 0, "VCC": 2})], ST + "lsm9ds1.pdf Table 20: SAD[1]=SDO/SA1", "verified"),
 "Sensors.MAX30208": unv("ADI MAX30208 Table 3 (not retrievable: analog.com unreachable)", "only GPIO1=GPIO0=0V -> A0h write (0x50) seen in search snippet"),
 "Sensors.MAX77818": unv("ADI MAX77818 (not retrieved)", "multi-target part"),
 "Sensors.MC3635": e(0x4C, [s("DOUT", {"GND": 0, "VCC": 0x20}, ["DOUTA1", "SDO"])], "mCube EV3635A Quick Start Guide APS-045-0017v1.1 p.5/12: default 0x4C, DOUT to VDD -> 0x6C (chip datasheet not read)", "secondary",
     aliases=["DOUTA1", "SDO"], note="recorded base 0 + 76/108 gave the same addresses; re-encoded as base 0x4C + 0x20; chip pin name unconfirmed -> aliases"),
 "Sensors.OB1203": e(0x53, [], "Renesas OB1203 7.7.1 'The 7 bit I2C address of the device is 53HEX'", "verified"),
 "Sensors.OV2640": e(0x30, [], "OmniVision OV2640 DS v1.6 p.18: 60/61", "verified"),
 "Sensors.PAC1934": {"i2c_base": None, "straps": "table", "pin_aliases": [], "source": "Microchip DS20005850A Table 5-1 (sparkfun mirror)", "confidence": "verified",
     "table": {"ADDRSEL resistor to GND (ohm)": {"0": 0x10, "499": 0x11, "806": 0x12, "1270": 0x13, "2050": 0x14, "3240": 0x15, "5230": 0x16, "8450": 0x17, "13300": 0x18, "21500": 0x19, "34000": 0x1A, "54900": 0x1B, "88700": 0x1C, "140000": 0x1D, "226000": 0x1E, "VDD": 0x1F}},
     "note": "resistor-coded: not applied (renode_parts reads any resistor to GND as GND); use I2C_ADDR"},
 "Sensors.SI70xx": e(0x40, [], "SiLabs Si7021-A20 sec 5 Table 10: 0x40 (Si7006 not read)", "verified"),
 "Sensors.SI7210": unv("SiLabs si7210 datasheet (403)", "address by part suffix; table not read"),
 "Sensors.TMP103": e(0x70, [], TI + "tmp103.pdf 7.5.8 Table 2: TMP103A..H = 1110000..1110111", "verified",
     variants=[{"re": "^TMP103" + c, "add": i} for i, c in enumerate("ABCDEFGH")], note="address by suffix letter; bare 'TMP103A' does not pass the name matcher (one variant letter), full MPN e.g. TMP103AYFFR does"),
 "Sensors.TMP108": e(0x48, [s("A0", {"GND": 0, "VCC": 1, "SDA": 2, "SCL": 3}, ["ADD0"])], TI + "tmp108.pdf SBOS663A 7.3.2 Table 2 (pin 'A0')", "verified", aliases=["ADD0"],
     note="datasheet pin is A0; recorded ADD0 kept as alias"),
 "Sensors.VEML7700": e(0x10, [], "Vishay 84286: 'slave address (7 bit) is set to 0010000 = 0x10'", "verified"),
 "Sensors.ZMOD4xxx": e(0, [], "Renesas ZMOD4410 datasheet: 'Default 7-bit slave address: 32HEX' (farnell/chipdip copies); ZMOD4510 0x33 only in Renode ZMOD4xxx.cs comment", "verified",
     variants=[{"re": "^ZMOD4410", "add": 0x32}], note="ZMOD4510 left unverified -> refused until a datasheet confirms 0x33"),
 "Timers.ABRTCMC": e(0x68, [], "Abracon AB-RTCMC-32.768kHz-B5ZE-S3 datasheet 'I2C slave address: read D1h, write D0h' (farnell); Renode register map (Control0..2, Seconds 0x03) matches this PCF8523-type variant", "secondary"),
 "Timers.RV8803_RTC": e(0x32, [], "Micro Crystal RV-8803-C7 app manual 'SLAVE ADDRESS' 0110010 (swarm quote; manual not re-read)", "secondary"),
}
json.dump(A, open(AUD, "w"), indent=1, sort_keys=True)
cat = json.load(open(CAT, encoding="utf-8"))
C = cat["classes"]
changes = []
for cls, a in sorted(A.items()):
    if cls not in C:
        print("NOT IN CATALOGUE", cls); continue
    c = C[cls]
    if a["confidence"] not in ("verified", "secondary") or a["i2c_base"] is None:
        continue
    new = {"i2c_base": a["i2c_base"], "straps": a["straps"]}
    if "variants" in a:
        new["variants"] = a["variants"]
    old = {k: c.get(k) for k in ("i2c_base", "straps", "variants") if k in c}
    if old != new:
        changes.append((cls, old, new))
        for k in ("i2c_base", "straps", "variants"):
            c.pop(k, None)
        c.update(new)
cat["source"] = cat["source"].replace("straps: pin (normalised name) -> amount added per level GND/VCC/SDA/SCL;",
  "straps: pin (normalised name, aliases: other names) -> amount added per level GND/VCC/SDA/SCL (a table that is no per-pin sum: base 0 + full address per level); variants: [{re on the normalised part number, add}] where the part number sets the address;")
json.dump(cat, open(CAT, "w", encoding="utf-8"), indent=1, sort_keys=True)
for cls, o, n in changes:
    print(cls, "\n   old", json.dumps(o), "\n   new", json.dumps(n))
print(len(changes), "changed")
