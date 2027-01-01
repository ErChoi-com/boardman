# Glasgow Interface Explorer

A tool that speaks to all kinds of chips, revision C3.

80.1 x 49.1 mm, 4 copper layers, 264 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 87 | 0 | 2,651 mm | 404 | 30.7 min |
| [Freerouting 2.6.0](freerouting/) | 111 | 0 | 2,706 mm | 383 | 30.1 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

Not finished by either. This design is hard for both: many connections between fine chips on four layers.

**boardman**

![Glasgow Interface Explorer: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![Glasgow Interface Explorer: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** the Glasgow Interface Explorer contributors
- **Original:** [GlasgowEmbedded/glasgow, hardware/boards/glasgow/revC3/glasgow.kicad_pcb, commit dea426cd62](https://github.com/GlasgowEmbedded/glasgow/blob/dea426cd629db21d567ed5848f4a2f2320ba2c26/hardware/boards/glasgow/revC3/glasgow.kicad_pcb)
- **Licence:** Apache License 2.0 (the project also offers 0-clause BSD), the text is in [LICENSE.txt](LICENSE.txt). The project's manual and licence files say so, for its design files too.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/glasgow
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
