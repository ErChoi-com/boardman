# The pocket gamepad's program

For Zephyr 4.2.0 and the nRF52840. It has never run on real hardware: everything below comes from simulators or is only built.

## Use

| Do | Get |
|---|---|
| press HOME | on |
| HOME for 3 s | off. It also goes off after 10 min without a touch, 5 min without a host, or at 3.2 V |
| HOME + START for 3 s | a new phone or computer may pair, for 3 minutes. The old one is sent away meanwhile |
| hold while switching on: A / B | Bluetooth as a standard gamepad / as SInput for Steam and SDL 3.4 (rumble, motion). Remembered |
| hold while switching on: X / Y | cable as a plain gamepad for phones / the Xbox way for computers. Remembered |
| hold while switching on: SELECT | forget what the sticks and triggers learned (after swapping a stick) |
| hold HOME while the cable goes in | a drive called POCKETPAD: drop `zephyr.uf2` on it |

Light: slow blink = looking for a known host, quick blink = a new host may pair, 2 s on = connected, two short ones every 3 s = battery low.

Bluetooth stops once a computer has set up the cable. A mere charger leaves it on.

If a known host keeps coming back while you pair a new one, switch its Bluetooth off: both race for the same place.

## Files

- `pins_to_overlay.py`: makes every pin from `../design/pins.py` at each build, and stops if PWM or I2C is on a pad beside the radio
- `src/logic.c`: buttons, sticks, triggers, battery, rumble, without hardware. `src/report.c`: the three report formats
- `src/pad_report.h`: the standard gamepad's description, the same file as in the ESP32 test
- `src/ble.c`, `usb.c`, `analog.c`, `motion.c`, `power.c`: the chip's side. `src/main.c`: the loop, once a millisecond

If a stick goes the wrong way on the real gamepad: one sign in `module_rises` in `logic.c`. Nobody has measured it yet. The same for
motion: the table `axis` in `motion.c`. Which way a trigger's reading goes is learned at the first pull.

## Build and test

```
west build -b pocket_pad .            # gives build/zephyr/zephyr.uf2
sh test/run.sh                        # the logic, plain gcc
west build -b native_sim/native/64 test/usb -d build-usb      # the cable side as a Linux program
python3 test/usb/check.py build-usb/zephyr/zephyr.exe [xpad.c]  # asks it what Windows and Linux ask
```
The last one needs a network card "zeth" with the address 198.51.100.2 (Zephyr's `net-setup.sh`, root).

## The very first program

The module comes empty. The start program is Adafruit_nRF52_Bootloader (MIT). Its first 4 KB are Nordic's MBR, binary only, under
Nordic's own licence. `bootloader/build.sh` builds it for this board, without Nordic's radio program.

The 5-pin header takes any SWD programmer. An ESP32 DevKit can be one with wireless-esp8266-dap by windowsair (MIT, runs on the ESP32 too):
flash it, wire SWDIO, SWCLK and ground, then `pyocd load --target nrf52840 pocket_pad_bootloader-*_nosd.hex` through it. NOT TESTED.
ESP32_nRF52_SWD by atc1441 (GPL-3.0) is another, but it takes plain .bin files and I saw no way in it to set the start program's address.

After that the gamepad comes up as the drive by itself. If a bad program ever locks you out, touch RESET (pin 4) to ground twice within half a second.

## Delay

Press to the end of the radio packet: median 5.2 ms, worst 9.3 ms over 1200 presses and releases at random moments (simulated, 7.5 ms turns, perfect link).
It is made of: up to 1.3 ms until the next look, up to 7.5 ms until the radio's next turn, 0.3 ms in the air. On the cable: a look every
1 ms plus the computer's own 1 ms turn, so about 2 ms at most (worked out, not measured).

## Current, estimated

Datasheet figures as remembered (nRF52840 without DC/DC: processor 6.3 mA, receiving 9.9 mA, sending at +4 dBm 21.4 mA, off 0.4 µA),
not read again for this. LSM6DSO 0.55 mA: read on ST's page. Assumed: 10 k sticks (0.7 mA for four), 1 to 2 mA for each HAL403SO, 15 to 25 % processor time.

| Mode | Battery current | 350 mAh lasts |
|---|---|---|
| playing, standard | 6 to 9 mA | 39 to 58 h |
| playing, SInput | 8 to 12 mA | 29 to 44 h |
| both motors all the time, 80 mA each | 170 mA | about 2 h |
| off | about 10 µA | years; the cell itself loses more |

Measure it on the first board.
