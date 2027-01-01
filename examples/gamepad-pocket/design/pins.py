"""Which pad of the radio module each signal has: pad -> (the chip's pin, the net)."""
PADS = {1: "P1.11", 2: "P1.10", 3: "P0.03", 4: "P0.28", 6: "P1.13", 7: "P0.02", 8: "P0.29", 9: "P0.31", 10: "P0.30", 11: "P0.00", 12: "P0.26", 13: "P0.01",
        14: "P0.06", 15: "P0.05", 16: "P0.08", 17: "P1.09", 18: "P0.04", 20: "P0.12", 22: "P0.07", 28: "P0.15", 30: "P0.17", 32: "P0.20", 33: "P0.13",
        34: "P0.22", 35: "P0.24", 36: "P1.00", 38: "P1.02", 40: "P1.04", 41: "P0.09", 42: "P1.06", 43: "P0.10"}
OTHERS = {5: "GND", 19: "VDD", 21: "GND", 23: "VDDH", 24: "GND", 25: "DCCH", 26: "nRESET", 27: "VBUS", 29: "D-", 31: "D+", 37: "SWDIO", 39: "SWDCLK"}
ANALOG = {3, 4, 7, 8, 9, 10, 15, 18}
SLOW = {1, 2, 6, 38, 40, 42, 41, 43, 17}        # beside the radio: Nordic asks for under 10 kHz there
NETS = {1: "BTN_A", 2: "BTN_B", 3: "STICK_LX", 4: "STICK_LY", 6: "BTN_X", 7: "TRIGGER_L", 8: "BTN_Y", 9: "VBAT_ADC",
        10: "TRIGGER_R", 11: "BTN_R", 12: "BTN_START", 13: "CHARGE_OFF", 14: "SCL", 15: "STICK_RX", 16: "SDA", 17: "BTN_HOME",
        18: "STICK_RY", 20: "MOTION_INT", 22: "BTN_RS", 28: "LED", 30: "SENSORS_ON", 32: "BTN_L", 33: "BTN_UP", 34: "BTN_SELECT",
        35: "RUMBLE_L", 36: "RUMBLE_R", 38: "BTN_RIGHT", 40: "BTN_LEFT", 41: "BTN_DOWN", 43: "BTN_LS"}
