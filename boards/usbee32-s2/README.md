# USBee32-S2

A development board with an ESP32-S2, a USB-A plug and a USB-C socket.

28.2 x 68.3 mm, 4 copper layers, 47 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 0 | 0 | 1,076 mm | 100 | 0.5 min |
| [Freerouting 2.6.0](freerouting/) | 0 | 0 | 1,157 mm | 82 | 1.4 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

A draw: both are finished without an error. In its first run boardman left 6 connections open, at the USB-C socket.

**boardman**

![USBee32-S2: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![USBee32-S2: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** dhairyashah1
- **Original:** [dhairyashah1/USBee32-S2, USBee32-S2/USBee32-S2.kicad_pcb, commit 7df962fd46](https://github.com/dhairyashah1/USBee32-S2/blob/7df962fd468293ca736b9269ad6fd7c3352ca15b/USBee32-S2/USBee32-S2.kicad_pcb)
- **Licence:** MIT, Copyright (c) 2021 dhairyashah1, the text is in [LICENSE.txt](LICENSE.txt). The project's LICENSE holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/usbee32-s2
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
