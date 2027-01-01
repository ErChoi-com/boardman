# Balthazar Unifying PCB

The board that joins the modules of the Balthazar laptop.

121 x 78.8 mm, 4 copper layers, 127 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 0 | 0 | 6,636 mm | 581 | 23.3 min |
| [Freerouting 2.6.0](freerouting/) | 1 | 10 | 6,622 mm | 381 | 12.7 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

**boardman**

![Balthazar Unifying PCB: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![Balthazar Unifying PCB: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** the Balthazar project (balthazar.space)
- **Original:** [balthazar-space/Unifying-PCB, kicad/Unifying.kicad_pcb, commit c5344fdb39](https://github.com/balthazar-space/Unifying-PCB/blob/c5344fdb39664979a36273fda187564dc22f19cb/kicad/Unifying.kicad_pcb)
- **Licence:** CERN Open Hardware Licence v2, Strongly Reciprocal (CERN-OHL-S 2.0), the text is in [LICENSE.txt](LICENSE.txt). The project's LICENSE.md holds it. Its README names the weaker form W instead; the stricter one is followed here.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/unifying-pcb
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
