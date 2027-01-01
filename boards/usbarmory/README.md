# USB armory Mk II LAN

A computer on a USB stick, in its version with a network socket.

75.5 x 19.7 mm, 6 copper layers, 205 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 51 | 0 | 1,818 mm | 328 | 32.3 min |
| [Freerouting 2.6.0](freerouting/) | 31 | 4 | 2,428 mm | 359 | 30.2 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

Not finished: 51 connections are still open. Freerouting left fewer, 31, with 4 rule errors.

**boardman**

![USB armory Mk II LAN: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![USB armory Mk II LAN: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** the USB armory authors (Andrea Barisani, Andrej Rosano, Daniele Bianco and others). Copyright (c) The USB armory authors
- **Original:** [inversepath/usbarmory, hardware/mark-two-lan/armory.kicad_pcb, commit aea8b3cf06](https://github.com/inversepath/usbarmory/blob/aea8b3cf06d7a0a6899621ddeee1b11f8cd7da56/hardware/mark-two-lan/armory.kicad_pcb)
- **Licence:** CERN Open Hardware Licence v2, Strongly Reciprocal (CERN-OHL-S 2.0), the text is in [LICENSE.txt](LICENSE.txt). The board's own folder holds it. Some of its part drawings come from SnapEDA, under CC BY-SA 4.0 with its design exception.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/usbarmory
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
