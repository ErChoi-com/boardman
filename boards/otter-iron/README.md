# Otter-Iron

A replacement board for the TS100 soldering iron, powered over USB-C.

84.2 x 10.2 mm, 4 copper layers, 64 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 2 | 0 | 647 mm | 104 | 14 min |
| [Freerouting 2.6.0](freerouting/) | 12 | 9 | 629 mm | 48 | 19.2 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

Not finished: 2 connections are still open, both at supply pins that other tracks shut in.

**boardman**

![Otter-Iron: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![Otter-Iron: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** Jana-Marie
- **Original:** [Jana-Marie/Otter-Iron, KiCAD/Otter-Iron/TS100C.kicad_pcb, commit 30869804de](https://github.com/Jana-Marie/Otter-Iron/blob/30869804de5b9dcf258fdd8d01b7f5dc086b3656/KiCAD/Otter-Iron/TS100C.kicad_pcb)
- **Licence:** GNU General Public License v3 (GPL-3.0), the text is in [LICENSE.txt](LICENSE.txt). The project's LICENSE holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/otter-iron
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
