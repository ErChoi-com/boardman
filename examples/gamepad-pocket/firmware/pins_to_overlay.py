"""design/pins.py -> the devicetree overlay with every pin of the gamepad. CMake runs it at each build; nothing is typed by hand.

python3 pins_to_overlay.py [pins.py]  writes the overlay to the screen, or says what is wrong with the pins and ends with 1."""
import importlib.util
import pathlib
import sys

sys.dont_write_bytecode = True
# The order of the bits in logic.h (enum button).
BUTTONS = ("A", "B", "X", "Y", "L", "R", "SELECT", "START", "HOME", "LS", "RS", "UP", "DOWN", "LEFT", "RIGHT")
# The order of the channels in analog.h.
ANALOG = ("STICK_LX", "STICK_LY", "STICK_RX", "STICK_RY", "TRIGGER_L", "TRIGGER_R", "VBAT_ADC")
AIN = {"P0.02": 0, "P0.03": 1, "P0.04": 2, "P0.05": 3, "P0.28": 4, "P0.29": 5, "P0.30": 6, "P0.31": 7}     # nRF52840 pin list
FAST = ("RUMBLE_L", "RUMBLE_R", "SDA", "SCL")                                                            # PWM and I2C


def load(path):
    spec = importlib.util.spec_from_file_location("pins", path)
    pins = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pins)
    return pins


def overlay(pins):
    need = {"BTN_" + b for b in BUTTONS} | set(ANALOG) | set(FAST) | {"LED", "SENSORS_ON", "CHARGE_OFF", "MOTION_INT"}
    pad = {net: p for p, net in pins.NETS.items()}
    wrong = [f"{n} has no pad" for n in sorted(need - set(pad))] + [f"this firmware doesn't know the net {n}" for n in sorted(set(pad) - need)]
    wrong += [f"{n} is on two pads" for n in pad if list(pins.NETS.values()).count(n) > 1]
    wrong += [f"pad {p} ({n}) isn't a pin of the chip" for n, p in pad.items() if p not in pins.PADS]
    wrong += [f"{n} is on pad {pad[n]}, beside the radio: PWM and I2C are too fast for it" for n in FAST if pad.get(n) in pins.SLOW]
    wrong += [f"{n} is on {pins.PADS[pad[n]]}, which can't measure a voltage" for n in ANALOG if n in pad and pins.PADS.get(pad[n]) not in AIN]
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
    buttons = ",\n\t\t\t       ".join(f"{gpio('BTN_' + b, up)} /* {b} */" for b in BUTTONS)
    return f"""/* Made from design/pins.py by pins_to_overlay.py. Don't edit. */
/ {{
	zephyr,user {{
		button-gpios = {buttons};
		home-gpios = {gpio("BTN_HOME", up)}; /* wakes the chip */
		led-gpios = {gpio("LED", "GPIO_ACTIVE_HIGH")};
		sensors-on-gpios = {gpio("SENSORS_ON", "GPIO_ACTIVE_HIGH")};
		charge-off-gpios = {gpio("CHARGE_OFF", "GPIO_ACTIVE_HIGH")};
		motion-int-gpios = {gpio("MOTION_INT", "GPIO_ACTIVE_HIGH")};
		analog-inputs = <{" ".join(str(AIN[pins.PADS[pad[n]]]) for n in ANALOG)}>; /* {" ".join(ANALOG)} */
		pwms = <&pwm0 0 PWM_USEC(50) PWM_POLARITY_NORMAL>, <&pwm0 1 PWM_USEC(50) PWM_POLARITY_NORMAL>; /* 20 kHz: left, right */
	}};
}};

&pinctrl {{
	motors: motors {{
		group1 {{
			psels = {psel("PWM_OUT0", "RUMBLE_L")}, {psel("PWM_OUT1", "RUMBLE_R")};
		}};
	}};
	motion: motion {{
		group1 {{
			psels = {psel("TWIM_SDA", "SDA")}, {psel("TWIM_SCL", "SCL")};
		}};
	}};
	motion_off: motion_off {{
		group1 {{
			psels = {psel("TWIM_SDA", "SDA")}, {psel("TWIM_SCL", "SCL")};
			low-power-enable;
		}};
	}};
}};

&pwm0 {{
	pinctrl-0 = <&motors>;
	pinctrl-1 = <&motors>;
	pinctrl-names = "default", "sleep";
}};

&i2c0 {{
	pinctrl-0 = <&motion>;
	pinctrl-1 = <&motion_off>;
	pinctrl-names = "default", "sleep";
}};
"""


if __name__ == "__main__":
    here = pathlib.Path(__file__).resolve().parent
    sys.stdout.write(overlay(load(sys.argv[1] if len(sys.argv) > 1 else here.parent / "design" / "pins.py")))
