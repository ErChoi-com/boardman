"""Which hole of the radio board each signal has, and which input of the switch chip each stick, trigger and button pair has.

The radio board is the "Pro Micro nRF52840" (also SuperMini, or "nice!nano compatible"). Holes are numbered from the USB end, seen from
above: 1 to 13 down the left side, 14 to 26 down the right side. Order from the photo of both sides in Zephyr's page for this board."""
PADS = {2: "P0.06", 3: "P0.08", 6: "P0.17", 7: "P0.20", 8: "P0.22", 9: "P0.24", 10: "P1.00", 11: "P0.11", 12: "P1.04", 13: "P1.06",
        19: "P0.31", 20: "P0.29", 21: "P0.02", 22: "P1.15", 23: "P1.13", 24: "P1.11", 25: "P0.10", 26: "P0.09"}
OTHERS = {1: "B-", 4: "GND", 5: "GND", 14: "B+", 15: "RAW", 16: "GND", 17: "RST", 18: "VCC"}
ANALOG = {19, 20, 21}
SLOW = {12, 13, 19, 20, 21, 22, 23, 24, 25, 26}        # beside the radio: Nordic asks for under 10 kHz there
NETS = {2: "BTN_L", 3: "MUX_A", 6: "MUX_B", 7: "MUX_C", 8: "BTN_UP", 9: "BTN_LEFT", 10: "RUMBLE_L", 11: "RUMBLE_R", 12: "BTN_RIGHT", 13: "BTN_DOWN",
        19: "MUX_OUT", 20: "VBAT_ADC", 21: "BTN_R", 22: "BTN_Y", 23: "BTN_X", 24: "BTN_B", 25: "BTN_A", 26: "BTN_HOME"}
# 74HC4051: which of its inputs 0 to 7
MUX = {"STICK_RX": 0, "PAIR_R": 1, "TRIGGER_R": 2, "STICK_RY": 3, "TRIGGER_L": 4, "STICK_LY": 5, "PAIR_L": 6, "STICK_LX": 7}
MUX_PINS = {0: 13, 1: 14, 2: 15, 3: 12, 4: 1, 5: 5, 6: 2, 7: 4}        # input -> leg
# two buttons share one input: SELECT or START pulls it down through 5.1 k, the stick's press through 15 k, 10 k pulls it up
PAIRS = {"PAIR_L": ("SELECT", "LS"), "PAIR_R": ("START", "RS")}
