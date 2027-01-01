# NodeMCU CO2

A board for a NodeMCU that measures CO2.

26.8 x 49 mm, 2 copper layers, 31 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 0 | 0 | 516 mm | 24 | 0.7 min |
| [Freerouting 2.6.0](freerouting/) | 1 | 2 | 549 mm | 21 | 0.4 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

**boardman**

![NodeMCU CO2: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![NodeMCU CO2: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** nerdyscout
- **Original:** [nerdyscout/NodeMCU, CO2/CO2.kicad_pcb, commit c270c5d489](https://github.com/nerdyscout/NodeMCU/blob/c270c5d489bf80618f0e62e25ca7cf8e2eec90f6/CO2/CO2.kicad_pcb)
- **Licence:** CERN Open Hardware Licence v1.2, the text is in [LICENSE.txt](LICENSE.txt). The board's own folder holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/nodemcu
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
