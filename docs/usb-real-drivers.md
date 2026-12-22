# Which operating systems' USB drivers can test a simulated board

tracewright's own USB host (`TracewrightUsbHost.cs`) is a quick check that this project wrote itself. Only a run against an
operating system's own driver shows that a computer recognises the board. Written December 2026.

| Host | Its own drivers take the board | Where it runs | Rights | In CI |
|---|---|---|---|---|
| Stock Linux kernel in QEMU | yes: HID and CDC serial, tested | Linux; Windows and macOS by design, not tried | none | yes, on the Linux job |
| The Linux PC itself | same USB/IP server; not tried with a PC's own `usbip` | Linux | root, for `usbip attach` | no |
| Windows | not tested: needs a third-party USB/IP client with a kernel driver | a user's own Windows PC | administrator | no |
| macOS | no: we know of no USB/IP client for it | - | - | no |

## How it works

1. The firmware runs in Renode, or an RP2040's in rp2040js. On the STM32F0, the model of the STM32F0's USB peripheral (`TracewrightStm32Usb.cs`) hands each packet to a
   USB/IP server (`TracewrightUsbIp.cs`), which listens on 127.0.0.1 only. The RP2040 has the same two in `rp2040_usb.mjs` and `usbip.mjs`.
2. QEMU starts an unmodified Ubuntu kernel with a small start-up disk: busybox, the kernel's modules and a test client.
   QEMU emulates the processor, so neither KVM nor administrator rights are needed.
3. The client connects to the server and passes the connection to the kernel's `vhci-hcd` driver. From then on the kernel
   sees a USB device and picks the driver itself.
4. The test reads the input events, the serial port and the kernel's log.

One such run takes 10 to 40 seconds, and the kernel is up in about 5. `tests/test_usbip.py` has the tests.

## What it showed

The gamepad example's unmodified firmware:

```
usb 1-1: new full-speed USB device number 2 using vhci_hcd
usb 1-1: New USB device found, idVendor=1209, idProduct=4701, bcdDevice= 1.00
input: DIY DIY Gamepad as /devices/platform/vhci_hcd.0/usb1/1-1/1-1:1.0/0003:1209:4701.0001/input/input3
hid-generic 0003:1209:4701.0001: input,hidraw0: USB HID v1.11 Gamepad [DIY DIY Gamepad] on usb-vhci_hcd.0-1/input0
```

Eight buttons and the d-pad pressed on the board arrive as the matching Linux events, the stick's volts as its axis, and
a rumble report from Linux sets the motor's PWM.

The same firmware with the report descriptor's last byte, End Collection, overwritten:

```
hid-generic 0003:1209:4701.0001: unknown main item tag 0x0
hid-generic 0003:1209:4701.0001: unbalanced collection at end of report description
hid-generic: probe of 0003:1209:4701.0001 failed with error -22
```

libopencm3's unmodified CDC example gets its serial port from `cdc-acm`, and every byte sent comes back.

TinyUSB's own examples, unmodified, on a simulated RP2040:

- `cdc_msc`: `cdc-acm` echoes text through its serial port; `usb-storage` finds its disk, and Linux reads the disk's
  README and writes a file that it finds again after mounting the disk anew.
- `hid_composite`: one interface becomes four input devices, a keyboard, a mouse, a stylus and a gamepad. They send nothing:
  the example waits for the BOOTSEL button, which can't be pressed here.

## Downloads and licences

- Ubuntu's `linux-image`, `linux-modules` and `linux-modules-extra` packages: 168 MB for 6.8.0-155. CI takes whichever
  version Ubuntu's signed package list names that day; it isn't pinned.
- QEMU (`qemu-system-x86`), busybox, zstd and cpio from the distribution.
- TinyUSB (MIT), from https://github.com/hathach/tinyusb at commit 7b6a802 of December 2026, and the Pico SDK 2.1.1
  (BSD 3-Clause), for the RP2040's test firmware. TinyUSB's `tools/get_deps.py` isn't run: the RP2040 needs nothing it fetches.
- The kernel, QEMU and busybox are under the GPL. They run as separate programs. Nothing of them is copied into this repository
  or linked with it.

## What this doesn't cover

- Cable, connector, signal quality, supply current and hubs: USB/IP carries finished transfers, not the wire.
- Only the STM32F042, the STM32F072 and the RP2040 have a USB model; only the F072 and the RP2040 were run.
- The ATmega32U4, and every other chip with USB: not covered.
- Audio: Linux's sound driver takes TinyUSB's `cdc_uac2`, but no sound gets through: every isochronous packet fails, while
  the device's other endpoints go on. This was tried once by hand; no test repeats it. Vendor-specific drivers: not tried.
- Suspend, resume and remote wakeup: the bus is never suspended over USB/IP, whatever the computer does. For the STM32F0 the
  small simulated host tests them.
- Windows and macOS judge descriptors by their own rules. A board that Linux takes can still fail there.
- Firmware built with ST's USB library or Zephyr: not tried yet. TinyUSB was only run on the RP2040.
