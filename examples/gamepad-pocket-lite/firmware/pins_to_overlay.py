"""design/pins.py -> the devicetree overlay with every pin of the gamepad. CMake runs it at each build; nothing is typed by hand.

python3 pins_to_overlay.py [pins.py]  writes the overlay to the screen, or says what is wrong with the pins and ends with 1."""
import importlib.util
import pathlib
import sys

sys.dont_write_bytecode = True
# The order of the bits in logic.h (enum button). The ones in PAIRED have no pin of their own: two share an input of the switch chip.
BUTTONS = ("A", "B", "X", "Y", "L", "R", "SELECT", "START", "HOME", "LS", "RS", "UP", "DOWN", "LEFT", "RIGHT")
PAIRED = {"PAIR_L": ("SELECT", "LS"), "PAIR_R": ("START", "RS")}                                         # the same in logic.c
# The order of the readings in analog.h.
MUXED = ("STICK_LX", "STICK_LY", "STICK_RX", "STICK_RY", "TRIGGER_L", "TRIGGER_R", "PAIR_L", "PAIR_R")
SELECT = ("MUX_A", "MUX_B", "MUX_C")
AIN = {"P0.02": 0, "P0.03": 1, "P0.04": 2, "P0.05": 3, "P0.28": 4, "P0.29": 5, "P0.30": 6, "P0.31": 7}     # nRF52840 pin list
FAST = ("RUMBLE_L", "RUMBLE_R", *SELECT)                                                                 # PWM, and eight steps a millisecond


def load(path):
    spec = importlib.util.spec_from_file_location("pins", path)
    pins = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pins)
    return pins


def overlay(pins):
    own = [b for b in BUTTONS if not any(b in two for two in PAIRED.values())]
    need = {"BTN_" + b for b in own} | {"MUX_OUT", "VBAT_ADC"} | set(FAST)
    pad = {net: p for p, net in pins.NETS.items()}
    wrong = [f"{n} has no hole" for n in sorted(need - set(pad))] + [f"this firmware doesn't know the net {n}" for n in sorted(set(pad) - need)]
    wrong += [f"{n} is in two holes" for n in pad if list(pins.NETS.values()).count(n) > 1]
    wrong += [f"hole {p} ({n}) isn't a pin of the chip" for n, p in pad.items() if p not in pins.PADS]
    wrong += [f"{n} is in hole {pad[n]}, beside the radio: too fast for it" for n in FAST if pad.get(n) in pins.SLOW]
    wrong += [f"{n} is on {pins.PADS[pad[n]]}, which can't measure a voltage" for n in ("MUX_OUT", "VBAT_ADC") if n in pad and pins.PADS.get(pad[n]) not in AIN]
    wrong += [] if pins.PAIRS == PAIRED else ["other pairs of buttons than logic.c knows"]
    wrong += [] if set(pins.MUX) == set(MUXED) and sorted(pins.MUX.values()) == list(range(8)) else ["the switch chip's inputs don't fit"]
    if wrong:
        sys.exit("pins.py: " + "; ".join(wrong))

    def split(net):
        port, pin = pins.PADS[pad[net]][1:].split(".")
        return int(port), int(pin)

    def gpio(net, flags):
        port, pin = split(net)
        return f"<&gpio{port} {pin} ({flags})>"

    def psel(what, net):
        port, pin = split(net)
        return f"<NRF_PSEL({what}, {port}, {pin})>"

    up = "GPIO_PULL_UP | GPIO_ACTIVE_LOW"
    first = ",\n\t\t\t       ".join(f"{gpio('BTN_' + b, up)} /* {b} */" for b in own)
    return f"""/* Made from design/pins.py by pins_to_overlay.py. Don't edit. */
/ {{
	zephyr,user {{
		button-gpios = {first};
		button-bits = <{" ".join(str(BUTTONS.index(b)) for b in own)}>;
		home-gpios = {gpio("BTN_HOME", up)}; /* wakes the chip, and the light hangs on it */
		mux-gpios = {", ".join(gpio(n, "GPIO_ACTIVE_HIGH") for n in SELECT)};
		mux-inputs = <{" ".join(str(pins.MUX[n]) for n in MUXED)}>; /* {" ".join(MUXED)} */
		analog-inputs = <{AIN[pins.PADS[pad["MUX_OUT"]]]} {AIN[pins.PADS[pad["VBAT_ADC"]]]}>; /* the switch chip, half the battery */
		pwms = <&pwm0 0 PWM_USEC(50) PWM_POLARITY_NORMAL>, <&pwm0 1 PWM_USEC(50) PWM_POLARITY_NORMAL>; /* 20 kHz: left, right */
	}};
}};

&pinctrl {{
	motors: motors {{
		group1 {{
			psels = {psel("PWM_OUT0", "RUMBLE_L")}, {psel("PWM_OUT1", "RUMBLE_R")};
		}};
	}};
}};

&pwm0 {{
	pinctrl-0 = <&motors>;
	pinctrl-1 = <&motors>;
	pinctrl-names = "default", "sleep";
}};
"""


if __name__ == "__main__":
    here = pathlib.Path(__file__).resolve().parent
    sys.stdout.write(overlay(load(sys.argv[1] if len(sys.argv) > 1 else here.parent / "design" / "pins.py")))
