# USBI2C01

A converter from USB to I2C for sensors, with a CP2112.

30 x 40.2 mm, 2 copper layers, 26 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 0 | 0 | 363 mm | 15 | 0.2 min |
| [Freerouting 2.6.0](freerouting/) | 1 | 5 | 372 mm | 6 | 2.3 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

**boardman**

![USBI2C01: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![USBI2C01: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** MLAB
- **Original:** [mlab-modules/USBI2C01, hw/sch_pcb/USBI2C01.kicad_pcb, commit 8fc108913f](https://github.com/mlab-modules/USBI2C01/blob/8fc108913f407128495c47fdca671d2adf68268c/hw/sch_pcb/USBI2C01.kicad_pcb)
- **Licence:** GNU General Public License v3 (GPL-3.0), the text is in [LICENSE.txt](LICENSE.txt). The project's LICENSE holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/usbi2c01
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
